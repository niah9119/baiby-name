package com.baibyname.controller;

import com.baibyname.dto.CandidateWithMembership;
import com.baibyname.llm.ChatCompletionRequest;
import com.baibyname.llm.ChatMessage;
import com.baibyname.llm.LlmGateway;
import com.baibyname.llm.StreamedResponse;
import com.baibyname.llm.StreamedToolCalls;
import com.baibyname.llm.ToolCall;
import com.baibyname.service.BrowseService;
import com.baibyname.service.FilterState;
import com.baibyname.service.FilterStateService;
import com.baibyname.service.InterviewFilterTools;
import com.baibyname.service.ShortlistService;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.data.domain.PageImpl;
import org.springframework.data.domain.PageRequest;
import org.springframework.security.test.context.support.WithMockUser;
import org.springframework.test.context.ContextConfiguration;
import org.springframework.test.web.servlet.MockMvc;
import reactor.core.publisher.Flux;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.*;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

/**
 * Unit tests for InterviewController with a mocked LLM gateway.
 *
 * <p>Stream tests call the controller directly and collect the Flux, which
 * avoids racing MockMvc's async response. Applying tool calls to the real
 * session state is covered in {@code NameLinkIntegrationTest} and
 * {@code InterviewFilterToolsTest}.</p>
 */
@WebMvcTest(InterviewController.class)
@ContextConfiguration(classes = {InterviewController.class, com.baibyname.config.WebConfig.class})
class InterviewControllerTest {

    private final ObjectMapper objectMapper = new ObjectMapper();

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private InterviewController interviewController;

    @MockBean
    private LlmGateway llmGateway;

    @MockBean
    private FilterStateService filterStateService;

    @MockBean
    private InterviewFilterTools filterTools;

    @MockBean
    private BrowseService browseService;

    @MockBean
    private ShortlistService shortlistService;

    private FilterState filterState;

    @BeforeEach
    void setUp() {
        filterState = new FilterState();
        when(filterStateService.getState()).thenReturn(filterState);
        when(browseService.getCandidatesForPageWithMembership(any(PageRequest.class)))
                .thenReturn(new PageImpl<CandidateWithMembership>(List.of(), PageRequest.of(0, 10), 0));
        when(shortlistService.getShortlistNameIds()).thenReturn(Set.of());
    }

    @Test
    @WithMockUser
    void interviewPageRendersSuccessfully() throws Exception {
        mockMvc.perform(get("/interview"))
                .andExpect(status().isOk())
                .andExpect(view().name("interview"));
    }

    @Test
    @WithMockUser
    void interviewPageShowsFilterState() throws Exception {
        filterState.getSexes().add("Boy");
        filterState.getCountries().add("SE");

        mockMvc.perform(get("/interview"))
                .andExpect(status().isOk())
                .andExpect(model().attribute("filterState", filterState));
    }

    @Test
    @WithMockUser
    void getState_returnsCurrentFilterState() throws Exception {
        filterState.getSexes().add("Girl");
        filterState.getCountries().add("NO");

        mockMvc.perform(get("/interview/state"))
                .andExpect(status().isOk())
                .andExpect(content().json("{\"sexes\":[\"Girl\"],\"countries\":[\"NO\"],\"celebrityFilter\":null,\"popularityFilter\":null}"));
    }

    // --- the chat stream ---

    @Test
    void streamChat_withEmptyStream_returnsDone() throws Exception {
        when(llmGateway.isAvailable()).thenReturn(true);
        when(llmGateway.chatCompletionStream(any(ChatCompletionRequest.class))).thenReturn(Flux.empty());

        assertThat(types(collect(interviewController.streamChat("Hello", Locale.ENGLISH))))
                .containsExactly("done");
    }

    @Test
    void streamChat_whenLlmUnavailable_returnsFriendlyMessage() {
        when(llmGateway.isAvailable()).thenReturn(false);

        List<JsonNode> events = collect(interviewController.streamChat("Hello", Locale.ENGLISH));

        assertThat(types(events)).containsExactly("message", "done");
        assertThat(events.get(0).get("content").asText()).contains("currently unavailable");
    }

    @Test
    void streamChat_whenStreamFailsMidway_endsWithFriendlyMessage() throws Exception {
        when(llmGateway.isAvailable()).thenReturn(true);
        when(llmGateway.chatCompletionStream(any(ChatCompletionRequest.class)))
                .thenReturn(Flux.error(new RuntimeException("connection reset")));

        List<JsonNode> events = collect(interviewController.streamChat("Hello", Locale.ENGLISH));

        assertThat(types(events)).containsExactly("message", "done");
        assertThat(events.get(0).get("content").asText()).contains("currently unavailable");
    }

    @Test
    void streamChat_streamsReplyTextAndOffersAllInterviewTools() throws Exception {
        when(llmGateway.isAvailable()).thenReturn(true);
        when(llmGateway.chatCompletionStream(any(ChatCompletionRequest.class)))
                .thenReturn(Flux.just(response(text("Boy or ")), response(text("girl names?"))));

        List<JsonNode> events = collect(interviewController.streamChat("Hello", Locale.ENGLISH));

        assertThat(types(events)).containsExactly("message", "message", "done");
        assertThat(events.get(0).get("content").asText() + events.get(1).get("content").asText())
                .isEqualTo("Boy or girl names?");
        verify(llmGateway).chatCompletionStream(argThat(request -> request.getTools().stream()
                .map(tool -> tool.getFunction().getName()).toList()
                .containsAll(List.of("set_sex", "set_countries", "set_popularity",
                        "set_celebrity", "request_rerank"))));
    }

    @Test
    void streamChat_joinsStreamedToolCallFragmentsIntoOneEventAndLeavesStateAlone() throws Exception {
        // A real OpenAI-compatible stream sends the name first, then the
        // argument JSON in pieces that carry only the call's index.
        when(llmGateway.isAvailable()).thenReturn(true);
        when(llmGateway.chatCompletionStream(any(ChatCompletionRequest.class)))
                .thenReturn(Flux.just(
                        response(text("Girl names it is.")),
                        response(toolCallFragment(0, "call_1", "set_sex", "")),
                        response(toolCallFragment(0, null, null, "{\"sex\":")),
                        response(toolCallFragment(0, null, null, "\"Girl\"}")),
                        response(toolCallFragment(1, "call_2", "set_countries", "{\"countries\":[\"SE\"]}"))));

        List<JsonNode> events = collect(interviewController.streamChat("Girls, in Sweden", Locale.ENGLISH));

        assertThat(types(events)).containsExactly("message", "toolCalls", "done");
        List<StreamedToolCalls.Call> calls = List.of(objectMapper.treeToValue(
                events.get(1).get("calls"), StreamedToolCalls.Call[].class));
        assertThat(calls).containsExactly(
                new StreamedToolCalls.Call("set_sex", "{\"sex\":\"Girl\"}"),
                new StreamedToolCalls.Call("set_countries", "{\"countries\":[\"SE\"]}"));
        // The stream runs off the request thread, where the session-scoped
        // filter state is out of reach: it must not apply anything itself.
        verifyNoInteractions(filterTools);
        verify(filterStateService, never()).addSex(any());
        verify(filterStateService, never()).addCountry(any());
    }

    // --- applying tool calls ---

    @Test
    @WithMockUser
    void applyToolCalls_appliesTheCallsOnceAndReturnsTheRefreshedList() throws Exception {
        when(filterTools.apply(anyList())).thenReturn(true);

        mockMvc.perform(post("/interview/filters").with(csrf())
                        .param("calls", "[{\"name\":\"set_sex\",\"arguments\":\"{\\\"sex\\\":\\\"Girl\\\"}\"}]"))
                .andExpect(status().isOk())
                .andExpect(view().name("interview :: candidate-list"))
                .andExpect(header().string("X-Filters-Changed", "true"));

        verify(filterTools, times(1)).apply(
                List.of(new StreamedToolCalls.Call("set_sex", "{\"sex\":\"Girl\"}")));
        verify(browseService).getCandidatesForPageWithMembership(
                PageRequest.of(0, InterviewController.CANDIDATE_PREVIEW_SIZE));
    }

    @Test
    @WithMockUser
    void applyToolCalls_reportsWhenNothingChanged() throws Exception {
        when(filterTools.apply(anyList())).thenReturn(false);

        mockMvc.perform(post("/interview/filters").with(csrf()).param("calls", "[]"))
                .andExpect(status().isOk())
                .andExpect(header().string("X-Filters-Changed", "false"));
    }

    @Test
    @WithMockUser
    void applyToolCalls_rejectsMalformedCalls() throws Exception {
        mockMvc.perform(post("/interview/filters").with(csrf()).param("calls", "not json"))
                .andExpect(status().isBadRequest());

        verifyNoInteractions(filterTools);
    }

    // --- helpers ---

    private List<JsonNode> collect(Flux<String> flux) {
        List<JsonNode> events = new ArrayList<>();
        for (String event : flux.collectList().block(Duration.ofSeconds(5))) {
            try {
                events.add(objectMapper.readTree(event));
            } catch (Exception e) {
                throw new AssertionError("SSE event is not JSON: " + event, e);
            }
        }
        return events;
    }

    private List<String> types(List<JsonNode> events) {
        return events.stream().map(e -> e.get("type").asText()).toList();
    }

    private StreamedResponse response(ChatMessage delta) {
        StreamedResponse response = new StreamedResponse();
        StreamedResponse.Choice choice = new StreamedResponse.Choice();
        choice.setDelta(delta);
        response.setChoices(List.of(choice));
        return response;
    }

    private ChatMessage text(String content) {
        ChatMessage delta = new ChatMessage();
        delta.setContent(content);
        return delta;
    }

    private ChatMessage toolCallFragment(int index, String id, String name, String arguments) {
        ToolCall call = new ToolCall();
        call.setIndex(index);
        call.setId(id);
        ToolCall.Function function = new ToolCall.Function();
        function.setName(name);
        function.setArguments(arguments);
        call.setFunction(function);
        ChatMessage delta = new ChatMessage();
        delta.setToolCalls(List.of(call));
        return delta;
    }
}
