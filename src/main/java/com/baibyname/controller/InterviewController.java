package com.baibyname.controller;

import com.baibyname.dto.CandidateWithMembership;
import com.baibyname.llm.ChatCompletionRequest;
import com.baibyname.llm.ChatMessage;
import com.baibyname.llm.LlmGateway;
import com.baibyname.llm.StreamedResponse;
import com.baibyname.llm.StreamedToolCalls;
import com.baibyname.service.BrowseService;
import com.baibyname.service.FilterState;
import com.baibyname.service.FilterStateService;
import com.baibyname.service.InterviewFilterTools;
import com.baibyname.service.ShortlistService;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.MessageSource;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Controller for the Interview feature - LLM-led conversation that sets filters.
 *
 * <p>The chat streams over SSE. When the LLM calls filter tools, the stream
 * joins the streamed pieces and hands the whole calls to the page, which posts
 * them to {@code POST /interview/filters}. They are applied there, on a request
 * thread with the user's session, because the filter state is session-scoped
 * and the reactive stream's thread has no session.</p>
 *
 * <p>Per ADR 0001, the LLM never produces names - the candidate list shown
 * next to the chat always comes from {@link BrowseService}, the same query
 * /browse uses, so both pages agree. Per ADR 0002, when the LLM is
 * unavailable the page still loads and lists names for the current filters;
 * only the conversation degrades to a friendly notice.</p>
 */
@Controller
@RequestMapping("/interview")
public class InterviewController {

    private static final Logger logger = LoggerFactory.getLogger(InterviewController.class);

    /** Number of candidates shown next to the chat; /browse holds the full list. */
    static final int CANDIDATE_PREVIEW_SIZE = 10;

    private static final String CANDIDATE_LIST_FRAGMENT = "interview :: candidate-list";

    static final String FILTERS_CHANGED_HEADER = "X-Filters-Changed";

    private final LlmGateway llmGateway;
    private final FilterStateService filterStateService;
    private final InterviewFilterTools filterTools;
    private final BrowseService browseService;
    private final ShortlistService shortlistService;
    private final MessageSource messageSource;
    private final ObjectMapper objectMapper = new ObjectMapper();

    public InterviewController(LlmGateway llmGateway, FilterStateService filterStateService,
                               InterviewFilterTools filterTools, BrowseService browseService,
                               ShortlistService shortlistService, MessageSource messageSource) {
        this.llmGateway = llmGateway;
        this.filterStateService = filterStateService;
        this.filterTools = filterTools;
        this.browseService = browseService;
        this.shortlistService = shortlistService;
        this.messageSource = messageSource;
    }

    /**
     * Show the interview page with chat panel and candidate list.
     *
     * <p>The candidate list is rendered from the database with the same query
     * as /browse (#163), so the two pages always agree. It works without the
     * LLM (ADR 0002).</p>
     *
     * @param model the model to populate
     * @return the template name
     */
    @GetMapping
    public String interviewPage(Model model) {
        populateCandidateModel(model);
        return "interview";
    }

    /**
     * Apply the tool calls the LLM made in the last chat turn, then render the
     * refreshed candidate list for the page to swap in.
     *
     * <p>The {@value #FILTERS_CHANGED_HEADER} response header says whether any
     * filter changed, so the page only reports a change that happened.</p>
     *
     * @param calls the whole tool calls, as the stream's {@code toolCalls} event gave them
     * @param model the model to populate
     * @param response the response, for the header
     * @return the candidate-list fragment
     */
    @PostMapping("/filters")
    public String applyToolCalls(@RequestParam String calls, Model model, HttpServletResponse response) {
        boolean changed = filterTools.apply(parseCalls(calls));
        response.setHeader(FILTERS_CHANGED_HEADER, Boolean.toString(changed));
        populateCandidateModel(model);
        return CANDIDATE_LIST_FRAGMENT;
    }

    /**
     * SSE endpoint for streaming chat responses.
     *
     * <p>Each event is a JSON object whose {@code type} is one of:
     * <ul>
     *   <li>{@code message} - a piece of the assistant's reply, in {@code content}</li>
     *   <li>{@code toolCalls} - the whole filter tool calls of this turn, in
     *       {@code calls}; the page posts them to {@code /interview/filters}</li>
     *   <li>{@code done} - the stream is complete</li>
     * </ul>
     *
     * @param message the user message
     * @param locale the current locale for system prompt language
     * @return a flux of streamed responses
     */
    @GetMapping(value = "/stream", produces = "text/event-stream")
    @ResponseBody
    public Flux<String> streamChat(@RequestParam String message,
                                   @RequestParam(defaultValue = "en") Locale locale) {
        ChatCompletionRequest request = ChatCompletionRequest.builder()
            .messages(List.of(
                ChatMessage.system(buildSystemPrompt(locale, filterStateService.getState())),
                ChatMessage.user(message)))
            .tools(InterviewFilterTools.definitions())
            .stream(true)
            .build();

        // Per ADR 0002 the page itself still loads and lists names for the
        // current filters; only the chat degrades.
        Flux<String> unavailable = Flux.defer(() -> Flux.just(
            event(Map.of("type", "message", "content", unavailableMessage(locale))),
            event(Map.of("type", "done"))));
        if (!llmGateway.isAvailable()) {
            return unavailable;
        }

        Flux<StreamedResponse> stream;
        try {
            stream = llmGateway.chatCompletionStream(request);
        } catch (LlmGateway.LlmUnavailableException e) {
            return unavailable;
        }

        StreamedToolCalls toolCalls = new StreamedToolCalls();
        return stream
            .concatMapIterable(response -> replyPieces(response, toolCalls))
            .concatWith(Flux.defer(() -> {
                List<StreamedToolCalls.Call> calls = toolCalls.calls();
                return calls.isEmpty()
                    ? Flux.empty()
                    : Flux.just(event(Map.of("type", "toolCalls", "calls", calls)));
            }))
            .concatWith(Flux.just(event(Map.of("type", "done"))))
            .onErrorResume(e -> {
                logger.warn("Interview chat stream failed: {}", e.toString());
                return unavailable;
            });
    }

    /** Collect tool-call fragments and turn reply text into {@code message} events. */
    private List<String> replyPieces(StreamedResponse response, StreamedToolCalls toolCalls) {
        List<String> events = new ArrayList<>();
        if (response.getChoices() == null) {
            return events;
        }
        for (var choice : response.getChoices()) {
            var delta = choice.getDelta();
            if (delta == null) {
                continue;
            }
            if (delta.getToolCalls() != null) {
                delta.getToolCalls().forEach(toolCalls::add);
            }
            if (delta.getContent() != null && !delta.getContent().isEmpty()) {
                events.add(event(Map.of("type", "message", "content", delta.getContent())));
            }
        }
        return events;
    }

    /**
     * Get the current filter state as JSON.
     *
     * @return the filter state
     */
    @GetMapping(value = "/state", produces = "application/json")
    @ResponseBody
    public FilterState getState() {
        return filterStateService.getState();
    }

    /**
     * Populate the model with the candidate list for the current filters.
     *
     * <p>Uses the exact same query as /browse (same filter state, same
     * service method), so the interview page and /browse show the same names
     * (#163). Every name comes from the database, never from the LLM (ADR 0001).</p>
     *
     * @param model the model to populate
     */
    private void populateCandidateModel(Model model) {
        Page<CandidateWithMembership> candidates =
                browseService.getCandidatesForPageWithMembership(
                        PageRequest.of(0, CANDIDATE_PREVIEW_SIZE));
        model.addAttribute("candidates", candidates);
        model.addAttribute("filterState", filterStateService.getState());
        model.addAttribute("shortlistNameIds", shortlistService.getShortlistNameIds());
    }

    private List<StreamedToolCalls.Call> parseCalls(String calls) {
        try {
            return objectMapper.readValue(calls, new TypeReference<List<StreamedToolCalls.Call>>() { });
        } catch (JsonProcessingException e) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "calls is not a list of tool calls");
        }
    }

    private String event(Map<String, Object> fields) {
        try {
            return objectMapper.writeValueAsString(fields);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("SSE event could not be serialised", e);
        }
    }

    private String unavailableMessage(Locale locale) {
        return messageSource.getMessage("advice.unavailable", null, locale);
    }

    /**
     * Build the system prompt for the interview.
     *
     * @param locale the current locale
     * @param currentState the current filter state
     * @return the system prompt
     */
    private String buildSystemPrompt(Locale locale, FilterState currentState) {
        boolean isSwedish = "sv".equals(locale.getLanguage());

        if (isSwedish) {
            return buildSwedishSystemPrompt(currentState);
        } else {
            return buildEnglishSystemPrompt(currentState);
        }
    }

    private String buildEnglishSystemPrompt(FilterState currentState) {
        StringBuilder prompt = new StringBuilder();
        prompt.append("You are an interview assistant helping users find baby names. ");
        prompt.append("Your role is to conduct a friendly, one-question-at-a-time conversation ");
        prompt.append("to understand the user's preferences, then set filters using the available tools.\n\n");

        prompt.append("CRITICAL RULES:\n");
        prompt.append("1. NEVER produce name suggestions - names come from the candidate list.\n");
        prompt.append("2. NEVER list or suggest concrete names in your responses.\n");
        prompt.append("3. Always explain what filter you set and why.\n");
        prompt.append("4. One question at a time - ask about sex preference, then countries, then popularity.\n");
        prompt.append("5. Use the tools to mutate the shared filter state.\n\n");

        prompt.append("Current filter state:\n");
        appendFilterStateLines(prompt, currentState, "Sex", "Countries", "Popularity", "Celebrity");

        prompt.append("\nAvailable tools:\n");
        prompt.append("- set_sex(sex): Set sex filter to 'Boy' or 'Girl'\n");
        prompt.append("- set_countries(countries): Set country codes array\n");
        prompt.append("- set_popularity(filterType): Set to 'common_lately' or 'uncommon_lately'\n");
        prompt.append("- set_celebrity(withCelebrity): Set to true or false\n");
        prompt.append("- request_rerank(threshold, taste): Note the user's taste in their own words, for ranking the list\n\n");

        prompt.append("Respond in English. Keep responses concise and helpful.");
        return prompt.toString();
    }

    private String buildSwedishSystemPrompt(FilterState currentState) {
        StringBuilder prompt = new StringBuilder();
        prompt.append("Du är en samtalssort som hjälper användare att hitta barnnamn. ");
        prompt.append("Din roll är att leda ett vänligt, ett-fråga-av-gång-samtal ");
        prompt.append("för att förstå användarens preferenser, och sedan ställa filter med tillgängliga verktyg.\n\n");

        prompt.append("KRITISKA REGLER:\n");
        prompt.append("1. SKAPA ALDRIG namnförslag - namn kommer från kandidatlistan.\n");
        prompt.append("2. LISTA ALDRIG eller föreslå konkreta namn i dina svar.\n");
        prompt.append("3. Förklara alltid vilket filter du ställer in och varför.\n");
        prompt.append("4. En fråga i taget - fråga om könspreferens, sedan länder, sedan populäritet.\n");
        prompt.append("5. Använd verktygen för att ändra den delade filterstatusen.\n\n");

        prompt.append("Aktuell filterstatus:\n");
        appendFilterStateLines(prompt, currentState, "Kön", "Länder", "Popularitet", "Kändis");

        prompt.append("\nTillgängliga verktyg:\n");
        prompt.append("- set_sex(sex): Ställ in könsfilter till 'Boy' eller 'Girl'\n");
        prompt.append("- set_countries(countries): Ställ in landskoder som array\n");
        prompt.append("- set_popularity(filterType): Ställ in till 'common_lately' eller 'uncommon_lately'\n");
        prompt.append("- set_celebrity(withCelebrity): Ställ in till true eller false\n");
        prompt.append("- request_rerank(threshold, taste): Anteckna användarens smak med egna ord, för att rangordna listan\n\n");

        prompt.append("Svara på svenska. Håll svar kortfattade och hjälpsamma.");
        return prompt.toString();
    }

    /** Append the current filter state to a prompt, with labels in the prompt's language. */
    private void appendFilterStateLines(StringBuilder prompt, FilterState currentState,
                                        String sex, String countries, String popularity, String celebrity) {
        if (!currentState.getSexes().isEmpty()) {
            prompt.append("- ").append(sex).append(": ").append(currentState.getSexes()).append("\n");
        }
        if (!currentState.getCountries().isEmpty()) {
            prompt.append("- ").append(countries).append(": ").append(currentState.getCountries()).append("\n");
        }
        if (currentState.getPopularityFilter() != null) {
            prompt.append("- ").append(popularity).append(": ").append(currentState.getPopularityFilter()).append("\n");
        }
        if (currentState.getCelebrityFilter() != null) {
            prompt.append("- ").append(celebrity).append(": ").append(currentState.getCelebrityFilter()).append("\n");
        }
    }
}
