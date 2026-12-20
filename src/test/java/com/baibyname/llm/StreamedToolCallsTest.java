package com.baibyname.llm;

import com.baibyname.llm.StreamedToolCalls.Call;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class StreamedToolCallsTest {

    @Test
    void joinsArgumentFragmentsByIndex() {
        StreamedToolCalls calls = new StreamedToolCalls();
        calls.add(fragment(0, "set_sex", ""));
        calls.add(fragment(0, null, "{\"sex\""));
        calls.add(fragment(0, null, ":\"Girl\"}"));

        assertThat(calls.calls()).containsExactly(new Call("set_sex", "{\"sex\":\"Girl\"}"));
    }

    @Test
    void keepsInterleavedCallsApartAndInOrder() {
        StreamedToolCalls calls = new StreamedToolCalls();
        calls.add(fragment(0, "set_sex", "{\"sex\":"));
        calls.add(fragment(1, "set_popularity", "{\"filterType\":"));
        calls.add(fragment(0, null, "\"Boy\"}"));
        calls.add(fragment(1, null, "\"common_lately\"}"));

        assertThat(calls.calls()).containsExactly(
                new Call("set_sex", "{\"sex\":\"Boy\"}"),
                new Call("set_popularity", "{\"filterType\":\"common_lately\"}"));
    }

    @Test
    void withoutIndexANameStartsANewCallAndOtherFragmentsContinueTheLatest() {
        StreamedToolCalls calls = new StreamedToolCalls();
        calls.add(fragment(null, "set_sex", "{\"sex\":"));
        calls.add(fragment(null, null, "\"Boy\"}"));
        calls.add(fragment(null, "set_celebrity", "{\"withCelebrity\":true}"));

        assertThat(calls.calls()).containsExactly(
                new Call("set_sex", "{\"sex\":\"Boy\"}"),
                new Call("set_celebrity", "{\"withCelebrity\":true}"));
    }

    @Test
    void leavesOutACallWhoseNameNeverArrived() {
        StreamedToolCalls calls = new StreamedToolCalls();
        calls.add(fragment(3, null, "{\"sex\":\"Boy\"}"));

        assertThat(calls.calls()).isEmpty();
    }

    private ToolCall fragment(Integer index, String name, String arguments) {
        ToolCall call = new ToolCall();
        call.setIndex(index);
        ToolCall.Function function = new ToolCall.Function();
        function.setName(name);
        function.setArguments(arguments);
        call.setFunction(function);
        return call;
    }
}
