package com.baibyname.service;

import com.baibyname.domain.Country;
import com.baibyname.llm.StreamedToolCalls.Call;
import com.baibyname.repository.CountryRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Optional;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.*;

/**
 * The Interview's tool calls against a real {@link FilterStateService}: each
 * valid call changes the Filters exactly once, and an invalid one changes nothing.
 */
class InterviewFilterToolsTest {

    private FilterStateService filterStateService;
    private RankedCandidatesService rankedCandidatesService;
    private InterviewFilterTools tools;

    @BeforeEach
    void setUp() {
        filterStateService = new FilterStateService();
        rankedCandidatesService = mock(RankedCandidatesService.class);
        CountryRepository countryRepository = mock(CountryRepository.class);
        when(countryRepository.findByCode(anyString())).thenReturn(Optional.empty());
        when(countryRepository.findByCode("SE")).thenReturn(Optional.of(new Country()));
        when(countryRepository.findByCode("NO")).thenReturn(Optional.of(new Country()));
        tools = new InterviewFilterTools(filterStateService, rankedCandidatesService, countryRepository);
    }

    private FilterState state() {
        return filterStateService.getState();
    }

    @Test
    void setSexMakesItTheOnlySexAndRepeatingItChangesNothing() {
        filterStateService.addSex("Boy");

        assertThat(tools.apply(List.of(new Call("set_sex", "{\"sex\":\"Girl\"}")))).isTrue();
        assertThat(state().getSexes()).containsExactly("Girl");

        int version = filterStateService.getFilterVersion();
        assertThat(tools.apply(List.of(new Call("set_sex", "{\"sex\":\"Girl\"}")))).isFalse();
        assertThat(state().getSexes()).containsExactly("Girl");
        assertThat(filterStateService.getFilterVersion()).isEqualTo(version);
    }

    @Test
    void setCountriesReplacesTheCountryFilterAndNormalisesCodes() {
        filterStateService.addCountry("NO");

        assertThat(tools.apply(List.of(new Call("set_countries", "{\"countries\":[\"se\"]}")))).isTrue();

        assertThat(state().getCountries()).containsExactly("SE");
    }

    @Test
    void setCountriesWithAnUnknownCodeChangesNothing() {
        filterStateService.addCountry("NO");

        assertThat(tools.apply(List.of(new Call("set_countries", "{\"countries\":[\"SE\",\"XX\"]}")))).isFalse();

        assertThat(state().getCountries()).containsExactly("NO");
    }

    @Test
    void setPopularityAndCelebrityApplyValidValues() {
        assertThat(tools.apply(List.of(
                new Call("set_popularity", "{\"filterType\":\"uncommon_lately\"}"),
                new Call("set_celebrity", "{\"withCelebrity\":false}")))).isTrue();

        assertThat(state().getPopularityFilter()).isEqualTo("uncommon_lately");
        assertThat(state().getCelebrityFilter()).isFalse();
    }

    @Test
    void requestRerankKeepsTheTasteNotesForRanking() {
        assertThat(tools.apply(List.of(new Call("request_rerank",
                "{\"threshold\":50,\"taste\":\"short, classic names\"}")))).isTrue();

        assertThat(state().getTasteNotes()).isEqualTo("short, classic names");
    }

    @Test
    void invalidCallsChangeNothing() {
        filterStateService.addSex("Boy");
        filterStateService.addCountry("SE");
        filterStateService.setCelebrityFilter(true);
        int version = filterStateService.getFilterVersion();

        boolean changed = tools.apply(List.of(
                new Call("set_sex", ""),                                  // arguments never arrived
                new Call("set_sex", "{\"sex\":\"Both\"}"),                // not an allowed value
                new Call("set_countries", "{}"),                          // missing list
                new Call("set_countries", "{\"countries\":\"SE\"}"),      // not a list
                new Call("set_popularity", "{\"filterType\":\"rare\"}"),
                new Call("set_celebrity", "{\"withCelebrity\":null}"),
                new Call("set_celebrity", "{\"withCelebrity\":\"yes\"}"),
                new Call("request_rerank", "{\"taste\":\"  \"}"),
                new Call("set_sex", "{\"sex\":"),                         // truncated JSON
                new Call("drop_tables", "{}")));

        assertThat(changed).isFalse();
        assertThat(state().getSexes()).containsExactly("Boy");
        assertThat(state().getCountries()).containsExactly("SE");
        assertThat(state().getCelebrityFilter()).isTrue();
        assertThat(state().getPopularityFilter()).isNull();
        assertThat(state().getTasteNotes()).isNull();
        assertThat(filterStateService.getFilterVersion()).isEqualTo(version);
        verify(rankedCandidatesService, never()).clear();
    }

    @Test
    void aChangeDropsTheCachedRankingOnce() {
        tools.apply(List.of(
                new Call("set_sex", "{\"sex\":\"Girl\"}"),
                new Call("set_countries", "{\"countries\":[\"SE\",\"NO\"]}")));

        assertThat(state().getSexes()).isEqualTo(Set.of("Girl"));
        assertThat(state().getCountries()).isEqualTo(Set.of("SE", "NO"));
        verify(rankedCandidatesService, times(1)).clear();
    }
}
