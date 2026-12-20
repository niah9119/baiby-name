package com.baibyname.llm;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Joins the fragments of streamed tool calls into whole calls.
 *
 * <p>An OpenAI-compatible stream sends each tool call in pieces: the first
 * fragment carries the {@code id} and function name, and the ones after it
 * carry only more of the argument JSON. Every fragment carries the call's
 * {@code index}. When a server leaves the index out, a fragment with a name
 * starts a new call and a fragment without one continues the latest call.</p>
 *
 * <p>Not thread-safe: feed it from one stream.</p>
 */
public class StreamedToolCalls {

    /** A whole tool call: the function name and its complete argument JSON. */
    public record Call(String name, String arguments) {
    }

    private static final class Builder {
        private String name;
        private final StringBuilder arguments = new StringBuilder();
    }

    private final Map<Integer, Builder> calls = new LinkedHashMap<>();
    private Integer latest;

    /**
     * Add one streamed fragment.
     *
     * @param fragment a tool-call delta from the stream
     */
    public void add(ToolCall fragment) {
        ToolCall.Function function = fragment.getFunction();
        String name = function != null ? function.getName() : null;

        Integer key = fragment.getIndex();
        if (key == null) {
            key = (name != null || latest == null) ? calls.size() : latest;
        }
        latest = key;

        Builder call = calls.computeIfAbsent(key, k -> new Builder());
        if (name != null) {
            call.name = name;
        }
        if (function != null && function.getArguments() != null) {
            call.arguments.append(function.getArguments());
        }
    }

    /**
     * The calls assembled so far, in stream order. A call whose name never
     * arrived is left out.
     *
     * @return the whole calls
     */
    public List<Call> calls() {
        List<Call> result = new ArrayList<>();
        for (Builder call : calls.values()) {
            if (call.name != null) {
                result.add(new Call(call.name, call.arguments.toString()));
            }
        }
        return result;
    }
}
