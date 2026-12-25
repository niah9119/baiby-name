package com.baibyname.repository;

import com.baibyname.domain.FamousBearer;

import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Every browse filter that narrows the candidate list, applied together in one query by
 * {@link GivenNameFilterRepository#findByFilter}.
 *
 * @param countryIds       selected countries; empty means all countries
 * @param sexes            selected sexes (Boy, Girl); empty means no sex filter
 * @param shareThreshold   percentage of a name's births the selected sexes must reach
 * @param subcategories    famous-bearer subcategories; empty means no category filter
 * @param popularity       Common Lately, Uncommon Lately, or no popularity filter
 * @param latelySince      first year of the "lately" window (inclusive) per country id;
 *                         a country without statistics is left out
 */
public record NameFilter(
        List<Long> countryIds,
        Set<String> sexes,
        double shareThreshold,
        Set<FamousBearer.Subcategory> subcategories,
        Popularity popularity,
        Map<Long, Integer> latelySince) {

    /** The rank a name must reach in a year to count as common that year. */
    public static final int COMMON_RANK = 100;

    public enum Popularity { ANY, COMMON_LATELY, UNCOMMON_LATELY }

    public NameFilter {
        countryIds = List.copyOf(countryIds);
        sexes = Set.copyOf(sexes);
        subcategories = Set.copyOf(subcategories);
        latelySince = Map.copyOf(latelySince);
        if (popularity == null) {
            popularity = Popularity.ANY;
        }
    }
}
