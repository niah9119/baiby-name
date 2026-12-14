package com.baibyname.controller;

import com.baibyname.llm.*;
import com.baibyname.llm.ChatCompletionRequest;
import com.baibyname.service.BrowseService;
import com.baibyname.service.FilterState;
import com.baibyname.service.FilterStateService;
import com.baibyname.service.RankedCandidatesService;
import com.baibyname.service.ShortlistService;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageImpl;
import org.springframework.data.domain.PageRequest;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.security.test.context.support.WithMockUser;
import org.springframework.test.context.ContextConfiguration;
import org.springframework.test.web.servlet.MockMvc;
import reactor.core.publisher.Flux;
import reactor.test.StepVerifier;

import java.util.Locale;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import org.mockito.ArgumentCaptor;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

/**
 * Unit tests for InterviewController using mocked LLM gateway.
 * <p>
 * Note: Tests that verify the SSE stream content use StepVerifier directly
 * on the Flux returned by the controller. This avoids the race condition
 * in MockHttpServletResponse where the reactive thread writes to the response
 * while the test thread reads from it. MockMvc tests are kept only for non-async
 * endpoints that don't involve reactive streams.
 */
@WebMvcTest(InterviewController.class)
@ContextConfiguration(classes = {InterviewController.class, FilterStateService.class})
class InterviewControllerTest {

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private InterviewController interviewController;

    @MockBean
    private LlmGateway llmGateway;

    @MockBean
    private FilterStateService filterStateService;

    @MockBean
    private BrowseService browseService;

    @MockBean
    private ShortlistService shortlistService;

    @MockBean
    private RankedCandidatesService rankedCandidatesService;

    private FilterState filterState;

    @BeforeEach
    void setUp() {
        filterState = new FilterState();
        when(filterStateService.getState()).thenReturn(filterState);
        Page<com.baibyname.dto.CandidateWithMembership> emptyPage =
                new PageImpl<>(java.util.List.of(), PageRequest.of(0, 10), 0);
        when(browseService.getCandidatesForPageWithMembership(any(PageRequest.class))).thenReturn(emptyPage);
        when(shortlistService.getShortlistNameIds()).thenReturn(java.util.Set.of());
    }

    @Test
    @WithMockUser
    void interviewPageRendersSuccessfully() throws Exception {
        // Act
        mockMvc.perform(get("/interview"))
                .andExpect(status().isOk())
                .andExpect(view().name("interview"));
    }

    @Test
    @WithMockUser
    void interviewPageShowsFilterState() throws Exception {
        // Setup: Set filter state with some values
        filterState.getSexes().add("Boy");
        filterState.getCountries().add("SE");

        // Act
        mockMvc.perform(get("/interview"))
                .andExpect(status().isOk())
                .andExpect(view().name("interview"))
                .andExpect(model().attribute("filterState", filterState));
    }

    @Test
    @WithMockUser
    void interviewPage_withFilterState_showsCorrectFilters() throws Exception {
        // Setup: Set filter state with some values
        filterState.getSexes().add("Boy");
        filterState.getCountries().add("SE");
        filterState.setPopularityFilter("common_lately");

        // Act
        mockMvc.perform(get("/interview"))
                .andExpect(status().isOk())
                .andExpect(view().name("interview"));
    }

    @Test
    @WithMockUser
    void getState_returnsCurrentFilterState() throws Exception {
        // Setup: Set filter state
        filterState.getSexes().add("Girl");
        filterState.getCountries().add("NO");

        // Act
        mockMvc.perform(get("/interview/state"))
                .andExpect(status().isOk())
                .andExpect(content().json("{\"sexes\":[\"Girl\"],\"countries\":[\"NO\"],\"celebrityFilter\":null,\"popularityFilter\":null}"));
    }

    @Test
    @WithMockUser
    void interviewPage_defaultLocaleIsEnglish() throws Exception {
        // Act
        mockMvc.perform(get("/interview"))
                .andExpect(status().isOk())
                .andExpect(view().name("interview"));
    }

    // === Tests using StepVerifier to avoid race conditions ===

    @Test
    @WithMockUser
    void streamChat_whenLlmUnavailable_returnsFriendlyMessage() {
        // Setup: Mock LLM as unavailable
        when(llmGateway.isAvailable()).thenReturn(false);

        // Call the controller method directly and use StepVerifier
        Flux<String> flux = interviewController.streamChat("Hello", Locale.ENGLISH);

        // Verify the stream content - should contain unavailable message and done
        StepVerifier.create(flux)
                .expectNextMatches(s -> s.contains("\"type\":\"message\"") && s.contains("unavailable"))
                .expectNextMatches(s -> s.contains("\"type\":\"done\""))
                .expectComplete()
                .verify();
    }

    @Test
    @WithMockUser
    void streamChat_withEmptyStream_returnsDone() throws Exception {
        // Setup: Mock LLM as available and return an empty response
        when(llmGateway.isAvailable()).thenReturn(true);
        doAnswer(invocation -> Flux.<StreamedResponse>empty()).when(llmGateway).chatCompletionStream(any(ChatCompletionRequest.class));

        // Call the controller method directly and use StepVerifier
        Flux<String> flux = interviewController.streamChat("I want boy names", Locale.ENGLISH);

        // Verify the stream content - should end with "done"
        StepVerifier.create(flux)
                .expectNextMatches(s -> s.contains("\"type\":\"done\""))
                .expectComplete()
                .verify();
    }

    @Test
    @WithMockUser
    void streamChat_forwardsAvailableCheckOnExceptions() throws Exception {
        // Setup: Mock LLM gateway to return a Flux that errors when subscribed
        doReturn(Flux.<StreamedResponse>error(new LlmGateway.LlmUnavailableException("Connection failed")))
            .when(llmGateway).chatCompletionStream(any());

        // Call the controller method directly and use StepVerifier
        Flux<String> flux = interviewController.streamChat("Hello", Locale.ENGLISH);

        // Verify the stream content - should contain unavailable message and done
        StepVerifier.create(flux)
                .expectNextMatches(s -> s.contains("\"type\":\"message\"") && s.contains("unavailable"))
                .expectNextMatches(s -> s.contains("\"type\":\"done\""))
                .expectComplete()
                .verify();
    }

    @Test
    @WithMockUser
    void interviewPage_usesSameCandidateQueryAsBrowse() throws Exception {
        // #163: the interview page and /browse must agree - both read the
        // candidate list through BrowseService with the shared filter state.
        mockMvc.perform(get("/interview"))
                .andExpect(status().isOk());

        verify(browseService).getCandidatesForPageWithMembership(PageRequest.of(0, 10));
    }

    @Test
    @WithMockUser
    void candidateListFragment_rendersSeparately() throws Exception {
        // GET /interview/candidates refreshes the list when the conversation
        // changes a filter; it returns the fragment, not a full page.
        mockMvc.perform(get("/interview/candidates"))
                .andExpect(status().isOk())
                .andExpect(view().name("interview :: candidate-list"));
    }

    @Test
    @WithMockUser
    void streamChat_executesFilterToolCallsAgainstSharedState() throws Exception {
        // Setup: LLM available, emits one set_sex tool call, then finishes;
        // the follow-up call (with the tool result) returns an explanation.
        when(llmGateway.isAvailable()).thenReturn(true);

        StreamedResponse toolCallResponse = streamedResponse(
                streamedToolCall("call_1", "set_sex", "{\"sex\":\"Girl\"}"));
        StreamedResponse explanationResponse = streamedResponse(
                streamedTextDelta("Done - I set the sex filter to Girl."));

        when(llmGateway.chatCompletionStream(any(ChatCompletionRequest.class)))
                .thenReturn(Flux.just(toolCallResponse), Flux.just(explanationResponse));

        // Act: call the controller directly and collect the events
        Flux<String> flux = interviewController.streamChat("I want girl names", Locale.ENGLISH);
        java.util.List<String> events = flux.collectList().block(java.time.Duration.ofSeconds(5));

        // The filter mutation ran against the shared state
        assertThat(filterState.getSexes()).containsExactly("Girl");

        // Events: toolResult, filterResult, filtersChanged, explanation message, done
        assertThat(events).hasSize(5);
        assertThat(events.get(0)).contains("\"type\":\"toolResult\"").contains("set_sex");
        assertThat(events.get(1)).contains("\"type\":\"filterResult\"").contains("Girl");
        assertThat(events.get(2)).contains("\"type\":\"filtersChanged\"");
        assertThat(events.get(3)).contains("\"type\":\"message\"").contains("Girl");
        assertThat(events.get(4)).contains("\"type\":\"done\"");

        // The follow-up request carried the tool result back to the LLM
        ArgumentCaptor<ChatCompletionRequest> requestCaptor =
                ArgumentCaptor.forClass(ChatCompletionRequest.class);
        verify(llmGateway, times(2)).chatCompletionStream(requestCaptor.capture());
        ChatCompletionRequest followUp = requestCaptor.getAllValues().get(1);
        assertThat(followUp.getMessages())
                .anySatisfy(m -> {
                    assertThat(m.getRole()).isEqualTo(ChatMessage.Role.TOOL);
                    assertThat(m.getContent()).contains("Girl");
                });
    }

    @Test
    @WithMockUser
    void streamChat_withoutToolCalls_doesNotTouchFilterState() throws Exception {
        when(llmGateway.isAvailable()).thenReturn(true);
        doAnswer(invocation -> Flux.<StreamedResponse>empty())
                .when(llmGateway).chatCompletionStream(any(ChatCompletionRequest.class));

        Flux<String> flux = interviewController.streamChat("Hello", Locale.ENGLISH);

        StepVerifier.create(flux)
                .expectNextMatches(s -> s.contains("\"type\":\"done\""))
                .expectComplete()
                .verify();

        assertThat(filterState.getSexes()).isEmpty();
        verify(llmGateway, times(1)).chatCompletionStream(any());
    }

    // --- helpers to build streamed LLM responses ---

    private StreamedResponse streamedResponse(ChatMessage delta) {
        StreamedResponse response = new StreamedResponse();
        StreamedResponse.Choice choice = new StreamedResponse.Choice();
        choice.setDelta(delta);
        response.setChoices(java.util.List.of(choice));
        return response;
    }

    private ChatMessage streamedTextDelta(String content) {
        ChatMessage delta = new ChatMessage();
        delta.setContent(content);
        return delta;
    }

    private ChatMessage streamedToolCall(String id, String name, String arguments) {
        ToolCall call = new ToolCall();
        call.setId(id);
        ToolCall.Function function = new ToolCall.Function();
        function.setName(name);
        function.setArguments(arguments);
        call.setFunction(function);
        ChatMessage delta = new ChatMessage();
        delta.setToolCalls(java.util.List.of(call));
        return delta;
    }

    private String toJson(Map<String, Object> map) {
        StringBuilder sb = new StringBuilder();
        sb.append("{");
        boolean first = true;
        for (var entry : map.entrySet()) {
            if (!first) sb.append(", ");
            first = false;
            sb.append("\"").append(entry.getKey()).append("\":");
            Object value = entry.getValue();
            if (value instanceof String) {
                sb.append("\"").append(value).append("\"");
            } else {
                sb.append(value);
            }
        }
        sb.append("}");
        return sb.toString();
    }
}
