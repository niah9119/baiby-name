package com.baibyname.service;

import com.baibyname.llm.InterviewTool;
import com.baibyname.llm.ReRankTool;
import com.baibyname.llm.StreamedToolCalls.Call;
import com.baibyname.llm.ToolDefinition;
import com.baibyname.repository.CountryRepository;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.function.Consumer;

/**
 * Applies the Interview's tool calls to the shared Filters.
 *
 * <p>The LLM only proposes filter changes (ADR 0001). This class checks each
 * call's arguments and applies it once, through the same
 * {@link FilterStateService} the browse page uses, so the Interview and
 * {@code /browse} always agree. A call with missing or invalid arguments
 * changes nothing.</p>
 *
 * <p>The filter state is session-scoped, so this must run on a request
 * thread, never on the thread of a reactive LLM stream.</p>
 */
@Service
public class InterviewFilterTools {

    private static final Set<String> SEXES = Set.of("Boy", "Girl");
    private static final Set<String> POPULARITY_FILTERS = Set.of("common_lately", "uncommon_lately");

    private final FilterStateService filterStateService;
    private final RankedCandidatesService rankedCandidatesService;
    private final CountryRepository countryRepository;
    private final ObjectMapper objectMapper = new ObjectMapper();

    public InterviewFilterTools(FilterStateService filterStateService,
                                RankedCandidatesService rankedCandidatesService,
                                CountryRepository countryRepository) {
        this.filterStateService = filterStateService;
        this.rankedCandidatesService = rankedCandidatesService;
        this.countryRepository = countryRepository;
    }

    /**
     * The tools the Interview offers the LLM.
     *
     * @return the tool definitions
     */
    public static List<ToolDefinition> definitions() {
        return List.of(
            InterviewTool.setSexTool(),
            InterviewTool.setCountriesTool(),
            InterviewTool.setPopularityTool(),
            InterviewTool.setCelebrityTool(),
            ReRankTool.reRankTool());
    }

    /**
     * Apply each call once, in order. Like a filter edit on {@code /browse},
     * any change drops the cached LLM ranking.
     *
     * @param calls whole tool calls from the LLM
     * @return whether the Filters changed
     */
    public boolean apply(List<Call> calls) {
        boolean changed = false;
        for (Call call : calls) {
            changed |= apply(call);
        }
        if (changed) {
            rankedCandidatesService.clear();
        }
        return changed;
    }

    private boolean apply(Call call) {
        JsonNode args = parse(call.arguments());
        if (args == null || call.name() == null) {
            return false;
        }
        return switch (call.name()) {
            case "set_sex" -> setSex(args.get("sex"));
            case "set_countries" -> setCountries(args.get("countries"));
            case "set_popularity" -> setPopularity(args.get("filterType"));
            case "set_celebrity" -> setCelebrity(args.get("withCelebrity"));
            case "request_rerank" -> setTasteNotes(args.get("taste"));
            default -> false;
        };
    }

    private JsonNode parse(String arguments) {
        if (arguments == null || arguments.isBlank()) {
            return null;
        }
        try {
            JsonNode node = objectMapper.readTree(arguments);
            return node.isObject() ? node : null;
        } catch (JsonProcessingException e) {
            return null;
        }
    }

    /** Make {@code sex} the only sex in the filter. */
    private boolean setSex(JsonNode value) {
        if (value == null || !value.isTextual() || !SEXES.contains(value.asText())) {
            return false;
        }
        return replace(filterStateService.getState().getSexes(), Set.of(value.asText()),
                filterStateService::addSex, filterStateService::removeSex);
    }

    /** Make the country filter exactly the listed known countries; an empty list clears it. */
    private boolean setCountries(JsonNode value) {
        if (value == null || !value.isArray()) {
            return false;
        }
        Set<String> codes = new LinkedHashSet<>();
        for (JsonNode element : value) {
            if (!element.isTextual()) {
                return false;
            }
            String code = element.asText().trim().toUpperCase(Locale.ROOT);
            if (countryRepository.findByCode(code).isEmpty()) {
                return false;
            }
            codes.add(code);
        }
        return replace(filterStateService.getState().getCountries(), codes,
                filterStateService::addCountry, filterStateService::removeCountry);
    }

    /** Add and remove through the service, so every change bumps the filter version. */
    private static boolean replace(Set<String> current, Set<String> wanted,
                                   Consumer<String> add, Consumer<String> remove) {
        boolean changed = false;
        for (String old : new ArrayList<>(current)) {
            if (!wanted.contains(old)) {
                remove.accept(old);
                changed = true;
            }
        }
        for (String value : wanted) {
            if (!current.contains(value)) {
                add.accept(value);
                changed = true;
            }
        }
        return changed;
    }

    private boolean setPopularity(JsonNode value) {
        if (value == null || !value.isTextual() || !POPULARITY_FILTERS.contains(value.asText())) {
            return false;
        }
        if (value.asText().equals(filterStateService.getState().getPopularityFilter())) {
            return false;
        }
        filterStateService.setPopularityFilter(value.asText());
        return true;
    }

    private boolean setCelebrity(JsonNode value) {
        if (value == null || !value.isBoolean()) {
            return false;
        }
        if (Boolean.valueOf(value.asBoolean()).equals(filterStateService.getState().getCelebrityFilter())) {
            return false;
        }
        filterStateService.setCelebrityFilter(value.asBoolean());
        return true;
    }

    /** Keep the user's taste in their own words for the LLM ranking on /browse. */
    private boolean setTasteNotes(JsonNode value) {
        if (value == null || !value.isTextual() || value.asText().isBlank()) {
            return false;
        }
        filterStateService.getState().setTasteNotes(value.asText().trim());
        return true;
    }
}
