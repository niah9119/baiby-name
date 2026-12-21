package com.baibyname.service;

import com.baibyname.domain.Country;
import com.baibyname.domain.FamousBearer;
import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameFamousBearer;
import com.baibyname.domain.NameStyle;
import com.baibyname.domain.NameDescription;
import com.baibyname.domain.NameStat;
import com.baibyname.dto.CountryStat;
import com.baibyname.repository.CountryRepository;
import com.baibyname.repository.GivenNameRepository;
import com.baibyname.repository.NameDescriptionRepository;
import com.baibyname.repository.NameStatRepository;
import com.baibyname.repository.NameStyleRepository;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.stereotype.Service;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.stream.Collectors;
import java.util.stream.Stream;

/**
 * Service for querying given names with intersection semantics across countries.
 * <p>
 * All country-based queries use intersection semantics: a name must be present
 * in ALL selected countries to be included in the results.
 */
@Service
public class GivenNameService {

    private final GivenNameRepository givenNameRepository;
    private final NameStatRepository nameStatRepository;
    private final NameStyleRepository nameStyleRepository;
    private final NameDescriptionRepository nameDescriptionRepository;
    private final CountryRepository countryRepository;

    public GivenNameService(GivenNameRepository givenNameRepository, NameStatRepository nameStatRepository,
                            NameStyleRepository nameStyleRepository,
                            NameDescriptionRepository nameDescriptionRepository,
                            CountryRepository countryRepository) {
        this.givenNameRepository = givenNameRepository;
        this.nameStatRepository = nameStatRepository;
        this.nameStyleRepository = nameStyleRepository;
        this.nameDescriptionRepository = nameDescriptionRepository;
        this.countryRepository = countryRepository;
    }

    /**
     * Find names known in all given countries (intersection semantics).
     *
     * @param countries the list of countries to search across
     * @param pageable  pagination parameters
     * @return page of names known in all specified countries
     */
    public Page<GivenName> findByNameKnownInAllCountries(List<Country> countries, Pageable pageable) {
        int countryCount = countries.size();
        return givenNameRepository.findByNameKnownInAllCountries(countryIds(countries), countryCount, pageable);
    }

    /**
     * Names known in all given countries that have a famous bearer in one of the subcategories.
     *
     * @param countries     the countries the name must be known in; must not be empty
     * @param subcategories famous-bearer subcategories; must not be empty
     * @param pageable      pagination; the page is ordered by name and its total counts the same set
     */
    public Page<GivenName> findByNameKnownInAllCountries(List<Country> countries,
                                                         Set<FamousBearer.Subcategory> subcategories,
                                                         Pageable pageable) {
        return givenNameRepository.findByNameKnownInAllCountriesAndSubcategories(
                countryIds(countries), countries.size(), subcategories, pageable);
    }

    /**
     * Count names known in all given countries (intersection semantics).
     *
     * @param countries the list of countries to search across
     * @return count of names known in all specified countries
     */
    public long countByNameKnownInAllCountries(List<Country> countries) {
        int countryCount = countries.size();
        return givenNameRepository.countByNameKnownInAllCountries(countryIds(countries), countryCount);
    }

    /**
     * Find names by sex (Boy or Girl) in all given countries.
     * A name must appear with the specified sex in EVERY selected country.
     *
     * @param countries the list of countries to search across
     * @param sex       the sex to filter by (Boy or Girl)
     * @param pageable  pagination parameters
     * @return page of names with the specified sex in all countries
     */
    public Page<GivenName> findBySexInAllCountries(List<Country> countries, String sex, Pageable pageable) {
        int countryCount = countries.size();
        return givenNameRepository.findBySexInAllCountries(countries, sex, countryCount, pageable);
    }

    /**
     * Count names by sex (Boy or Girl) in all given countries.
     *
     * @param countries the list of countries to search across
     * @param sex       the sex to filter by (Boy or Girl)
     * @return count of names with the specified sex in all countries
     */
    public long countBySexInAllCountries(List<Country> countries, String sex) {
        int countryCount = countries.size();
        return givenNameRepository.countBySexInAllCountries(countries, sex, countryCount);
    }

    /**
     * Names the sex filter keeps: the selected sexes make up at least
     * {@link BrowseService#SHARE_THRESHOLD}% of the name's recorded births, in the
     * selected countries taken together, or in all countries when none is selected.
     * When subcategories are given, the name must also have a famous bearer in one of them.
     * The page's total counts the same set.
     *
     * @param countries     countries to count births in; empty means all countries
     * @param sexes         selected sexes (Boy, Girl); must not be empty
     * @param subcategories famous-bearer subcategories; empty means no such filter
     * @param pageable      pagination; the page is ordered by name
     */
    public Page<GivenName> findBySexShare(List<Country> countries, Set<String> sexes,
                                          Set<FamousBearer.Subcategory> subcategories,
                                          Pageable pageable) {
        double threshold = BrowseService.SHARE_THRESHOLD;
        if (countries.isEmpty()) {
            return subcategories.isEmpty()
                    ? givenNameRepository.findBySexShare(sexes, threshold, pageable)
                    : givenNameRepository.findBySexShareAndSubcategories(sexes, threshold, subcategories, pageable);
        }
        List<Long> countryIds = countryIds(countries);
        return subcategories.isEmpty()
                ? givenNameRepository.findBySexShareInCountries(countryIds, sexes, threshold, pageable)
                : givenNameRepository.findBySexShareInCountriesAndSubcategories(
                        countryIds, sexes, threshold, subcategories, pageable);
    }

    private static List<Long> countryIds(List<Country> countries) {
        return countries.stream().map(Country::getId).toList();
    }

    /**
     * Years counted by "lately": the current year and the four before it.
     */
    static int lastFiveYearsStartYear(int currentYear) {
        return currentYear - 4;
    }

    /**
     * Popularity filter as a paginated query (#171), applied together with the sex-share
     * rule and the category when they are set, so the page and its total describe the
     * same set. One query for both sides of the split; see
     * {@link com.baibyname.repository.GivenNameRepository#findBySexSharePopularityInCountriesAndSubcategories}
     * for the rule, including what happens with no country selected.
     *
     * @param countries     selected countries; empty means none selected, and then the
     *                      filter reads over the Name Universe (CONTEXT.md)
     * @param sexes         selected sexes; empty means no sex filter
     * @param subcategories famous-bearer subcategories; empty means no category filter
     * @param common        true for "common lately", false for "uncommon lately"
     * @param currentYear   the reference year for "last 5 years"
     * @param pageable      pagination; the page is ordered by name
     */
    public Page<GivenName> findByPopularity(List<Country> countries, Set<String> sexes,
                                            Set<FamousBearer.Subcategory> subcategories,
                                            boolean common, int currentYear, Pageable pageable) {
        // The top of the "last 5 years" range is the current year, so a future-dated
        // statistic cannot make a name Common Lately early. Uncommon Lately passes 0 as
        // the first year, which makes every year of every name "lately"; the query
        // chooses Common / Uncommon with that one value (see its javadoc).
        int statYear = common ? lastFiveYearsStartYear(currentYear) : 0;
        long categoryRank = subcategories.isEmpty() ? 0 : 1;
        double threshold = BrowseService.SHARE_THRESHOLD;
        // The share of both sexes is the whole record, so with no sex selected every name
        // with recorded births passes and the popularity filter alone decides.
        java.util.Set<String> sexesForShare = sexes.isEmpty() ? Set.of("Boy", "Girl") : sexes;

        List<Long> countryIds = countries.isEmpty()
                ? allCountryIds()
                : countryIds(countries);
        // With countries selected, Common Lately needs a top-100 row in every one of them
        // and Uncommon Lately every other name known in every one of them. With none
        // selected, every country is selected: a top-100 row somewhere is Common Lately,
        // and Uncommon Lately is every name.
        return givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                countryIds, sexesForShare, threshold, countryIds.size(), categoryRank,
                statYear, currentYear, subcategories, pageable);
    }

    private List<Long> allCountryIds() {
        return countryRepository.findAll().stream().map(Country::getId).toList();
    }

    /**
     * Check if a name is Common Lately in a specific country.
     *
     * @param givenName the name to check
     * @param country   the country to check against
     * @param currentYear the reference year for "last 5 years" calculation
     * @return true if the name is in top 100 in any of the last 5 years
     */
    public boolean isCommonLately(GivenName givenName, Country country, int currentYear) {
        int minYear = currentYear - 4;  // last 5 years including current year
        return nameStatRepository.isCommonLately(givenName, country, minYear);
    }

    /**
     * Find the set of sexes associated with a given name in a country.
     *
     * @param givenName the name to check
     * @param country   the country to check against
     * @return set of sexes (Boy, Girl, or both) for this name in this country
     */
    public Set<String> findSexesForGivenNameAndCountry(GivenName givenName, Country country) {
        return nameStatRepository.findSexesForGivenNameAndCountry(givenName, country);
    }

    /**
     * Get detailed data for a name landing page.
     *
     * @param name the name to look up
     * @return Optional containing name details if found, empty otherwise
     */
    public Optional<NameDetails> getByName(String name) {
        return givenNameRepository.findByNameWithBearers(name)
                .map(gn -> buildNameDetails(gn, gn.getId(), givenNameRepository.findNameStatsWithCountry(gn)));
    }

    /**
     * Find the origin and meaning text to show for a name in the visitor's language.
     * <p>
     * English only to start: when the requested language has no row but English does,
     * the English text is returned and marked with {@code isFallback} so the page can
     * say the text is shown in English. Most names have no row at all.
     *
     * @param name             the name to look up
     * @param language         the visitor's language code, e.g. "sv" or "en"
     * @return Optional containing the text if any row exists for the name
     */
    public Optional<NameDescriptionText> findDescription(String name, String language) {
        return givenNameRepository.findByName(name)
                .flatMap(gn -> {
                    List<NameDescription> descriptions = nameDescriptionRepository.findByGivenNameId(gn.getId());
                    Optional<NameDescription> exact = descriptions.stream()
                            .filter(d -> language.equalsIgnoreCase(d.getLanguage()))
                            .findFirst();
                    if (exact.isPresent()) {
                        NameDescription d = exact.get();
                        return Optional.of(new NameDescriptionText(d.getText(), d.getSourceUrl(),
                                d.getSourceLicence(), d.getLanguage(), false));
                    }
                    // Visitor's language has no text: fall back to English and say so
                    return descriptions.stream()
                            .filter(d -> FALLBACK_LANGUAGE.equalsIgnoreCase(d.getLanguage()))
                            .findFirst()
                            .map(d -> new NameDescriptionText(d.getText(), d.getSourceUrl(),
                                    d.getSourceLicence(), d.getLanguage(), true));
                });
    }

    /**
     * Find similar names (same first letter or shared countries).
     *
     * @param nameDetails the name details to find similar ones for
     * @return list of similar names
     */
    public List<GivenName> findSimilarNames(NameDetails nameDetails) {
        List<GivenName> byStarting = givenNameRepository.findSimilarByNameStartingWith(
                nameDetails.name(), nameDetails.id());
        List<GivenName> byCountries = givenNameRepository.findSimilarBySharedCountries(
                nameDetails.id(), Pageable.ofSize(10));

        // Combine and deduplicate
        return Stream.concat(byStarting.stream(), byCountries.stream())
                .distinct()
                .limit(10)
                .toList();
    }

    /**
     * Find similar names (same first letter or shared countries).
     *
     * @param givenName the name to find similar ones for
     * @return list of similar names
     */
    public List<GivenName> findSimilarNames(GivenName givenName) {
        List<GivenName> byStarting = givenNameRepository.findSimilarByNameStartingWith(
                givenName.getName(), givenName.getId());
        List<GivenName> byCountries = givenNameRepository.findSimilarBySharedCountries(
                givenName.getId(), Pageable.ofSize(10));

        // Combine and deduplicate
        return Stream.concat(byStarting.stream(), byCountries.stream())
                .distinct()
                .limit(10)
                .toList();
    }

    private NameDetails buildNameDetails(GivenName givenName, Long id, List<NameStat> stats) {
        // Use the explicitly fetched stats instead of relying on the lazy collection
        Map<String, List<NameStat>> countryStatsRaw = stats.stream()
                .collect(Collectors.groupingBy(
                        ns -> ns.getCountry().getCode(),
                        Collectors.mapping(ns -> ns, Collectors.toList())
                ));

        // Build aggregated CountryStat objects for each country
        Map<String, CountryStat> countryStats = countryStatsRaw.entrySet().stream()
                .collect(Collectors.toMap(
                        Map.Entry::getKey,
                        entry -> CountryStat.from(entry.getKey(), entry.getValue())
                ));

        return new NameDetails(
                givenName.getName(),
                id,
                givenName.getCreatedAt(),
                givenName.getNameStyle(),
                givenName.getFamousBearers().stream()
                        .map(NameFamousBearer::getFamousBearer)
                        .collect(Collectors.toSet()),
                countryStats
        );
    }

    /**
     * The language shown when the visitor's own language has no text.
     */
    public static final String FALLBACK_LANGUAGE = "en";

    /**
     * The origin and meaning text to show for a name, with its source credit.
     *
     * @param text        the prose itself (data, rendered escaped, never as a message key)
     * @param sourceUrl   where the text came from
     * @param sourceLicence licence under which the text may be shown
     * @param language    the language of {@code text}
     * @param isFallback  true when shown because the visitor's language has no text
     */
    public record NameDescriptionText(
            String text,
            String sourceUrl,
            String sourceLicence,
            String language,
            boolean isFallback
    ) {
        /** The site the text came from, e.g. "en.wiktionary.org", as readable link text. */
        public String sourceSite() {
            return sourceUrl.replaceFirst("^https?://(www\\.)?", "").replaceFirst("[/?#].*$", "");
        }
    }

    /**
     * Data transfer object for name landing page details.
     */
    public record NameDetails(
            String name,
            Long id,
            OffsetDateTime createdAt,
            NameStyle style,
            Set<FamousBearer> famousBearers,
            Map<String, CountryStat> countryStats
    ) {}

    private GivenName findByName(String name) {
        return givenNameRepository.findByName(name)
                .orElseThrow(() -> new IllegalArgumentException("Name not found: " + name));
    }

    // --- Style Attribute Filters ---

    /**
     * Find names with style score (traditional/modern) in a range.
     * style_score: -100 (very traditional) to +100 (very modern).
     *
     * @param minScore minimum style score (inclusive)
     * @param maxScore maximum style score (inclusive)
     * @return list of names within the style score range
     */
    public List<GivenName> findByStyleScoreRange(short minScore, short maxScore) {
        return nameStyleRepository.findByStyleScoreBetween(minScore, maxScore);
    }

    /**
     * Find names with a specific syllable count.
     *
     * @param syllableCount the exact syllable count
     * @return list of names with the specified syllable count
     */
    public List<GivenName> findBySyllableCount(short syllableCount) {
        return nameStyleRepository.findBySyllableCount(syllableCount);
    }

    /**
     * Find names with sound character in a range.
     * sound_character: -100 (soft) to +100 (strong).
     *
     * @param minCharacter minimum sound character (inclusive)
     * @param maxCharacter maximum sound character (inclusive)
     * @return list of names within the sound character range
     */
    public List<GivenName> findBySoundCharacterRange(short minCharacter, short maxCharacter) {
        return nameStyleRepository.findBySoundCharacterBetween(minCharacter, maxCharacter);
    }

    /**
     * Find names with the specified origin.
     *
     * @param origin the cultural origin (e.g., "English", "Scandinavian", "Latin")
     * @return list of names with the specified origin
     */
    public List<GivenName> findByOrigin(String origin) {
        return nameStyleRepository.findByOrigin(origin);
    }

    /**
     * Find names with the specified international status.
     *
     * @param international true for international names, false for culture-specific
     * @return list of names with the specified international status
     */
    public List<GivenName> findByInternational(boolean international) {
        return nameStyleRepository.findByInternational(international);
    }
}
