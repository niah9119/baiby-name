package com.baibyname.controller;

import com.baibyname.dto.CandidateWithMembership;
import com.baibyname.llm.*;
import com.baibyname.service.BrowseService;
import com.baibyname.service.FilterState;
import com.baibyname.service.FilterStateService;
import com.baibyname.service.RankedCandidatesService;
import com.baibyname.service.ShortlistService;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.web.bind.annotation.*;

import reactor.core.publisher.Flux;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Controller for the Interview feature - LLM-led conversation that sets filters.
 *
 * <p>This controller provides an SSE endpoint for streaming chat responses.
 * Tool calls the LLM makes are executed server-side against the shared
 * filter state ({@link FilterStateService}), which is the single source of
 * truth for the Candidate List on both the interview and browse pages.</p>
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

    /** Number of candidates shown next to the chat; /browse holds the full list. */
    private static final int CANDIDATE_PREVIEW_SIZE = 10;

    private final LlmGateway llmGateway;
    private final FilterStateService filterStateService;
    private final BrowseService browseService;
    private final ShortlistService shortlistService;
    private final RankedCandidatesService rankedCandidatesService;

    public InterviewController(LlmGateway llmGateway, FilterStateService filterStateService,
                               BrowseService browseService, ShortlistService shortlistService,
                               RankedCandidatesService rankedCandidatesService) {
        this.llmGateway = llmGateway;
        this.filterStateService = filterStateService;
        this.browseService = browseService;
        this.shortlistService = shortlistService;
        this.rankedCandidatesService = rankedCandidatesService;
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
     * Render the candidate-list fragment on its own.
     *
     * <p>Used to refresh the names next to the chat when the conversation
     * changes a filter (the SSE stream emits a {@code filtersChanged} event
     * that the page swaps this fragment in for). Same query and filter state
     * as /browse, so the results are identical.</p>
     *
     * @param model the model to populate
     * @return the candidate-list fragment
     */
    @GetMapping("/candidates")
    public String candidateListFragment(Model model) {
        populateCandidateModel(model);
        return "interview :: candidate-list";
    }

    /**
     * SSE endpoint for streaming chat responses.
     *
     * <p>The endpoint sends chat messages as server-sent events. Each event is
     * a JSON object with {@code type}, {@code content}, and optional {@code toolResult}.</p>
     *
     * <p>{@code type} can be:
     * <ul>
     *   <li>{@code message} - a chat message from the assistant</li>
     *   <li>{@code toolResult} - the LLM asked to change a filter</li>
     *   <li>{@code filtersChanged} - the shared filter state was mutated;
     *       the page should refresh its candidate list from
     *       {@code GET /interview/candidates}</li>
     *   <li>{@code done} - the stream is complete</li>
     * </ul>
     *
     * <p>Filter-setting tool calls are executed server-side against the shared
     * filter state, then re-sent to the LLM so it can explain the change and
     * continue the conversation (ADR 0001: it sets filters, it never produces
     * names).</p>
     *
     * @param message the user message
     * @param locale the current locale for system prompt language
     * @return a flux of streamed responses
     */
    @GetMapping(value = "/stream", produces = "text/event-stream")
    @ResponseBody
    public Flux<String> streamChat(@RequestParam String message,
                                   @RequestParam(defaultValue = "en") Locale locale) {
        // Get current filter state for system prompt
        FilterState currentState = filterStateService.getState();

        // Build system prompt based on locale
        String systemPrompt = buildSystemPrompt(locale, currentState);

        // Build initial user message
        List<ChatMessage> messages = new ArrayList<>();
        messages.add(ChatMessage.system(systemPrompt));
        messages.add(ChatMessage.user(message));

        // Build request with tool definitions
        ChatCompletionRequest request = ChatCompletionRequest.builder()
            .messages(messages)
            .tools(List.of(
                InterviewTool.setSexTool(),
                InterviewTool.setCountriesTool(),
                InterviewTool.setPopularityTool(),
                InterviewTool.setCelebrityTool()
            ))
            .stream(true)
            .build();

        // Check LLM availability. Per ADR 0002 the page itself still loads and
        // lists names for the current filters; only the chat degrades.
        if (!llmGateway.isAvailable()) {
            return Flux.just(
                toJson(Map.of("type", "message", "content", getUnavailableMessage(locale))),
                toJson(Map.of("type", "done")));
        }

        try {
            Flux<StreamedResponse> stream = llmGateway.chatCompletionStream(request);

            // Collect tool calls the LLM emits in the stream, run them against
            // the shared filter state once the stream ends, and emit the
            // follow-up request (with tool results) if anything changed.
            List<ToolCall> pendingToolCalls = new ArrayList<>();
            boolean[] filtersChanged = {false};

            Flux<String> events = stream
                .flatMap(response -> {
                    List<String> out = new ArrayList<>();

                    for (var choice : response.getChoices()) {
                        var delta = choice.getDelta();
                        if (delta == null) {
                            continue;
                        }
                        var toolCalls = delta.getToolCalls();

                        if (toolCalls != null && !toolCalls.isEmpty()) {
                            for (var toolCall : toolCalls) {
                                if (toolCall.getFunction() == null
                                        || toolCall.getFunction().getName() == null) {
                                    continue;
                                }
                                pendingToolCalls.add(toolCall);
                                out.add(toJson(Map.of(
                                    "type", "toolResult",
                                    "toolName", toolCall.getFunction().getName(),
                                    "toolId", toolCall.getId() != null ? toolCall.getId() : "")));
                                // Execute immediately: the filter state must be
                                // current before the stream ends and any
                                // subscriber observes the change.
                                String result = executeFilterTool(
                                        toolCall.getFunction().getName(),
                                        toolCall.getFunction().getArguments());
                                if (!result.startsWith("Unknown tool")) {
                                    filtersChanged[0] = true;
                                }
                                out.add(toJson(Map.of(
                                    "type", "filterResult",
                                    "toolId", toolCall.getId() != null ? toolCall.getId() : "",
                                    "result", result)));
                            }
                        } else if (delta.getContent() != null) {
                            out.add(toJson(Map.of(
                                "type", "message",
                                "content", delta.getContent())));
                        }
                    }

                    return Flux.fromIterable(out);
                })
                .thenMany(Flux.defer(() -> {
                    List<String> out = new ArrayList<>();
                    // Tool calls were executed as they streamed in; here we only
                    // react to whether any filter actually changed.
                    boolean anyFiltersChanged = filtersChanged[0];

                    if (anyFiltersChanged) {
                        // Tell the page to refresh its candidate list.
                        out.add(toJson(Map.of("type", "filtersChanged")));

                        // Re-send to the LLM with the tool results so it can
                        // explain the change and continue the conversation.
                        ChatCompletionRequest followUpRequest = buildFollowUpRequest(
                                locale, message, pendingToolCalls);

                        Flux<String> followUpEvents;
                        try {
                            followUpEvents = llmGateway.chatCompletionStream(followUpRequest)
                                .flatMapIterable(next -> {
                                    List<String> followOut = new ArrayList<>();
                                    for (var choice : next.getChoices()) {
                                        var delta = choice.getDelta();
                                        if (delta != null && delta.getContent() != null) {
                                            followOut.add(toJson(Map.of(
                                                "type", "message",
                                                "content", delta.getContent())));
                                        }
                                    }
                                    return followOut;
                                });
                        } catch (LlmGateway.LlmUnavailableException e) {
                            // The follow-up call failed; the filter change still stands.
                            followUpEvents = Flux.empty();
                        }

                        return followUpEvents.concatWith(
                                Flux.just(toJson(Map.of("type", "done"))));
                    }

                    out.add(toJson(Map.of("type", "done")));
                    return Flux.fromIterable(out);
                }));

            return events;
        } catch (LlmGateway.LlmUnavailableException e) {
            return Flux.just(
                toJson(Map.of("type", "message", "content", getUnavailableMessage(locale))),
                toJson(Map.of("type", "done")));
        }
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
        Set<Long> shortlistNameIds = shortlistService.getShortlistNameIds();
        model.addAttribute("shortlistNameIds", shortlistNameIds);
        model.addAttribute("candidatePreviewSize", CANDIDATE_PREVIEW_SIZE);
    }

    /**
     * Execute a filter-setting tool call from the LLM against the shared
     * filter state. The LLM never produces names (#163) - filter tools only.
     *
     * @param toolName the tool name
     * @param arguments the raw JSON arguments
     * @return a human-readable summary of the change
     */
    private String executeFilterTool(String toolName, String arguments) {
        switch (toolName) {
            case "set_sex": {
                String sex = extractStringArgument(arguments, "sex");
                if ("Boy".equals(sex) || "Girl".equals(sex)) {
                    if (!filterStateService.getState().getSexes().contains(sex)) {
                        filterStateService.addSex(sex);
                    }
                    return "Sex filter set to: " + sex;
                }
                return "Unknown tool: " + toolName + " (invalid sex: " + sex + ")";
            }
            case "set_countries": {
                // Clear the country filters and add every supported country the
                // tool listed, so the state reflects exactly what the LLM chose.
                List<String> countries = extractArrayArgument(arguments, "countries");
                filterStateService.getState().getCountries().clear();
                filterStateService.updateState(filterStateService.getState());
                for (String country : countries) {
                    filterStateService.addCountry(country);
                }
                return "Countries filter set to: " + countries;
            }
            case "set_popularity": {
                String filterType = extractStringArgument(arguments, "filterType");
                if ("common_lately".equals(filterType) || "uncommon_lately".equals(filterType)) {
                    filterStateService.setPopularityFilter(filterType);
                    return "Popularity filter set to: " + filterType;
                }
                return "Unknown tool: " + toolName + " (invalid filterType: " + filterType + ")";
            }
            case "set_celebrity": {
                Boolean value = extractBooleanArgument(arguments, "withCelebrity");
                filterStateService.setCelebrityFilter(value);
                return "Celebrity filter set to: " + value;
            }
            default:
                return "Unknown tool: " + toolName;
        }
    }

    /**
     * Build the follow-up request that carries the executed tool results back
     * to the LLM, so it can explain the change and continue the conversation.
     *
     * @param locale the current locale
     * @param userMessage the user message the conversation was on
     * @param toolCalls the filter tool calls the LLM emitted
     * @return the follow-up request
     */
    private ChatCompletionRequest buildFollowUpRequest(Locale locale, String userMessage,
                                                       List<ToolCall> toolCalls) {
        List<ChatMessage> followUp = new ArrayList<>();
        followUp.add(ChatMessage.system(buildSystemPrompt(locale, filterStateService.getState())));
        followUp.add(ChatMessage.user(userMessage));
        for (ToolCall toolCall : toolCalls) {
            followUp.add(ChatMessage.tool(
                    executeFilterTool(toolCall.getFunction().getName(),
                            toolCall.getFunction().getArguments()),
                    toolCall.getFunction().getName()));
        }
        return ChatCompletionRequest.builder()
            .messages(followUp)
            .stream(true)
            .build();
    }

    private String extractStringArgument(String json, String key) {
        // Simple JSON string extraction
        String pattern = "\"" + key + "\"\\s*:\\s*\"([^\"]*)\"";
        java.util.regex.Matcher matcher = java.util.regex.Pattern.compile(pattern).matcher(json);
        if (matcher.find()) {
            return matcher.group(1);
        }
        return null;
    }

    /**
     * Extract a string-array argument from JSON, e.g. {@code {"countries": ["SE","NO"]}}.
     */
    private List<String> extractArrayArgument(String json, String key) {
        List<String> values = new ArrayList<>();
        if (json == null) {
            return values;
        }
        int keyIndex = json.indexOf("\"" + key + "\"");
        if (keyIndex < 0) {
            return values;
        }
        int bracketStart = json.indexOf('[', keyIndex);
        if (bracketStart < 0) {
            return values;
        }
        int bracketEnd = json.indexOf(']', bracketStart);
        if (bracketEnd < 0) {
            return values;
        }
        String array = json.substring(bracketStart + 1, bracketEnd);
        java.util.regex.Matcher matcher = java.util.regex.Pattern.compile("\"([^\"]*)\"").matcher(array);
        while (matcher.find()) {
            values.add(matcher.group(1));
        }
        return values;
    }

    /**
     * Extract a boolean argument from JSON, e.g. {@code {"withCelebrity": true}}.
     * Returns null when the value is null or absent.
     */
    private Boolean extractBooleanArgument(String json, String key) {
        if (json == null) {
            return null;
        }
        String pattern = "\"" + key + "\"\\s*:\\s*(true|false|null)";
        java.util.regex.Matcher matcher = java.util.regex.Pattern.compile(pattern).matcher(json);
        if (!matcher.find()) {
            return null;
        }
        return switch (matcher.group(1)) {
            case "true" -> Boolean.TRUE;
            case "false" -> Boolean.FALSE;
            default -> null;
        };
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
        appendFilterStateLines(prompt, currentState);

        prompt.append("\nAvailable tools:\n");
        prompt.append("- set_sex(sex): Set sex filter to 'Boy' or 'Girl'\n");
        prompt.append("- set_countries(countries): Set country codes array\n");
        prompt.append("- set_popularity(filterType): Set to 'common_lately' or 'uncommon_lately'\n");
        prompt.append("- set_celebrity(withCelebrity): Set to true or false\n\n");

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
        appendFilterStateLines(prompt, currentState);

        prompt.append("\nTillgängliga verktyg:\n");
        prompt.append("- set_sex(sex): Ställ in könsfilter till 'Boy' eller 'Girl'\n");
        prompt.append("- set_countries(countries): Ställ in landskoder som array\n");
        prompt.append("- set_popularity(filterType): Ställ in till 'common_lately' eller 'uncommon_lately'\n");
        prompt.append("- set_celebrity(withCelebrity): Ställ in till true eller false\n\n");

        prompt.append("Svara på svenska. Håll svar kortfattade och hjälpsamma.");
        return prompt.toString();
    }

    /** Append the current filter state to a prompt, shared by both languages. */
    private void appendFilterStateLines(StringBuilder prompt, FilterState currentState) {
        if (!currentState.getSexes().isEmpty()) {
            prompt.append("- Sex: ").append(currentState.getSexes()).append("\n");
        }
        if (!currentState.getCountries().isEmpty()) {
            prompt.append("- Countries: ").append(currentState.getCountries()).append("\n");
        }
        if (currentState.getPopularityFilter() != null) {
            prompt.append("- Popularity: ").append(currentState.getPopularityFilter()).append("\n");
        }
        if (currentState.getCelebrityFilter() != null) {
            prompt.append("- Celebrity: ").append(currentState.getCelebrityFilter()).append("\n");
        }
    }

    private String toJson(Map<String, Object> map) {
        // Simple JSON serialization
        StringBuilder sb = new StringBuilder();
        sb.append("{");
        boolean first = true;
        for (var entry : map.entrySet()) {
            if (!first) sb.append(", ");
            first = false;
            sb.append("\"").append(entry.getKey()).append("\":");
            Object value = entry.getValue();
            if (value instanceof String) {
                sb.append("\"").append(escapeJson((String) value)).append("\"");
            } else {
                sb.append(value);
            }
        }
        sb.append("}");
        return sb.toString();
    }

    private String escapeJson(String value) {
        return value.replace("\\", "\\\\")
                .replace("\"", "\\\"")
                .replace("\n", "\\n")
                .replace("\r", "\\r")
                .replace("\t", "\\t");
    }

    private String getUnavailableMessage(Locale locale) {
        if ("sv".equals(locale.getLanguage())) {
            return "Tjänsten är för tillfället inte tillgänglig. Försök igen senare.";
        } else {
            return "The service is currently unavailable. Please try again later.";
        }
    }
}