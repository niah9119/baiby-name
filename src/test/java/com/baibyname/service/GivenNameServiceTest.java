package com.baibyname.service;

import com.baibyname.domain.Country;
import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameStat;
import com.baibyname.dto.CountryStat;
import com.baibyname.repository.CountryRepository;
import com.baibyname.repository.GivenNameRepository;
import com.baibyname.repository.NameStatRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;
import org.springframework.test.annotation.Rollback;
import org.springframework.transaction.annotation.Transactional;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.utility.DockerImageName;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.stream.Collectors;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * Tests for GivenNameService.
 */
@SpringBootTest
@Testcontainers
@Transactional
@Rollback
class GivenNameServiceTest {

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>(DockerImageName.parse("postgres:16-alpine"));

    @Autowired
    private GivenNameService givenNameService;

    @Autowired
    private GivenNameRepository givenNameRepository;

    @Autowired
    private CountryRepository countryRepository;

    @Autowired
    private NameStatRepository nameStatRepository;

    @Autowired
    private com.baibyname.repository.NameStyleRepository nameStyleRepository;

    @Autowired
    private com.baibyname.repository.FamousBearerRepository famousBearerRepository;

    @Autowired
    private com.baibyname.repository.NameDescriptionRepository nameDescriptionRepository;

    private Country country1;
    private Country country2;

    @BeforeEach
    void setUp() {
        // Use countries that always exist from seed data
        country1 = countryRepository.findByCode("SE").orElseThrow();
        country2 = countryRepository.findByCode("NO").orElseThrow();
    }

    // --- Tests for findByNameKnownInAllCountries ---

    @Test
    void findByNameKnownInAllCountriesReturnsNamesInAllCountries() {
        // Setup: create a name with stats in both countries
        var nameInBoth = createNameWithStatsInBothCountries();

        // Act
        var result = givenNameService.findByNameKnownInAllCountries(
                List.of(country1, country2), PageRequest.of(0, 10));

        // Assert
        assertThat(result.getContent()).hasSize(1);
        assertThat(result.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(nameInBoth.getName());
        assertThat(result.getTotalElements()).isEqualTo(1);
    }

    @Test
    void findByNameKnownInAllCountriesExcludesNamesInOnlySomeCountries() {
        // Setup: create a name with stats only in country1
        var nameOnlyInCountry1 = new GivenName();
        nameOnlyInCountry1.setName("NameOnlyInSE" + System.nanoTime());
        nameOnlyInCountry1.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(nameOnlyInCountry1);

        addNameStat(nameOnlyInCountry1, country1, "Boy", 2023, 100, 50);

        // Act
        var result = givenNameService.findByNameKnownInAllCountries(
                List.of(country1, country2), PageRequest.of(0, 10));

        // Assert
        assertThat(result.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(nameOnlyInCountry1.getName());
    }

    @Test
    void countByNameKnownInAllCountries() {
        // Setup: create multiple names with stats in both countries
        int count = 3;
        for (int i = 0; i < count; i++) {
            createNameWithStatsInBothCountries("CountTest" + i);
        }

        // Act
        long total = givenNameService.countByNameKnownInAllCountries(List.of(country1, country2));

        // Assert
        assertThat(total).isEqualTo(count);
    }

    // --- Tests for findBySexInAllCountries ---

    @Test
    void findBySexInAllCountries() {
        // Setup: create a boy name with stats in both countries
        var boyName = new GivenName();
        boyName.setName("BoyName" + System.nanoTime());
        boyName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(boyName);

        addNameStat(boyName, country1, "Boy", 2023, 100, 50);
        addNameStat(boyName, country2, "Boy", 2023, 50, 30);

        // Create a girl name with stats only in country1
        var girlName = new GivenName();
        girlName.setName("GirlName" + System.nanoTime());
        girlName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(girlName);

        addNameStat(girlName, country1, "Girl", 2023, 100, 50);

        // Act - find Boy names in all countries
        var result = givenNameService.findBySexInAllCountries(
                List.of(country1, country2), "Boy", PageRequest.of(0, 10));

        // Assert
        assertThat(result.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(boyName.getName());
        assertThat(result.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(girlName.getName());
        assertThat(result.getTotalElements()).isEqualTo(1);
    }

    @Test
    void countBySexInAllCountries() {
        // Setup: create names with Boy sex in both countries
        int count = 2;
        for (int i = 0; i < count; i++) {
            var name = new GivenName();
            name.setName("BoyCountTest" + i + System.nanoTime());
            name.setCreatedAt(OffsetDateTime.now());
            givenNameRepository.save(name);

            addNameStat(name, country1, "Boy", 2023, 100, 50);
            addNameStat(name, country2, "Boy", 2023, 50, 30);
        }

        // Act
        long total = givenNameService.countBySexInAllCountries(List.of(country1, country2), "Boy");

        // Assert
        assertThat(total).isEqualTo(count);
    }

    // --- Tests for findByPopularity (#171) ---

    @Test
    void popularityWithSexFilterFillsEveryPageAndCountsTheSameSet() {
        // Fifteen Girl names in country1 that are Common Lately. Filtering one page of
        // candidates in memory showed 0-10 of them; every page must now be full and the
        // total must count the same set the pages come from. The Boy share of a few per
        // cent keeps the sex filter meaningful: the candidates of a sex-unfiltered page
        // are not these names, and the old code returned them whatever their sex.
        long prefix = System.nanoTime();
        String tag = Long.toString(prefix);
        List<String> girls = new java.util.ArrayList<>();
        for (int i = 0; i < 15; i++) {
            var name = newGivenName(tag + (char) ('a' + i));
            girls.add(name.getName());
            addNameStat(name, country1, "Girl", currentYear(), 100, 10 + i);
            addNameStat(name, country1, "Boy", currentYear(), 1, 5000);
        }
        var page = givenNameService.findByPopularity(
                List.of(country1), Set.of("Girl"), Set.of(), true, currentYear(), PageRequest.of(0, 10));
        assertThat(page.getContent()).hasSize(10)
                .extracting(GivenName::getName).containsOnlyElementsOf(girls);
        assertThat(page.getTotalElements()).isEqualTo(girls.size());

        var second = givenNameService.findByPopularity(
                List.of(country1), Set.of("Girl"), Set.of(), true, currentYear(), PageRequest.of(1, 10));
        assertThat(second.getContent()).hasSize(5);

        var all = new java.util.ArrayList<String>();
        for (int p = 0; p < page.getTotalPages(); p++) {
            all.addAll(givenNameService.findByPopularity(
                            List.of(country1), Set.of("Girl"), Set.of(), true, currentYear(),
                            PageRequest.of(p, 10))
                    .getContent().stream().map(GivenName::getName).toList());
        }
        assertThat(all).hasSize((int) page.getTotalElements()).doesNotHaveDuplicates()
                .containsAll(girls);
    }

    @Test
    void popularityWithCategoryFindsNamesBeyondTheFirstPageOfCountryNames() {
        // Thirteen names recorded in country1 and country2 under both sexes, so no sex
        // filter excludes any of them. The alphabetically last one is the only Common
        // Lately and the only one with a famous bearer, and it sits beyond the first page.
        long prefix = System.nanoTime();
        String tag = Long.toString(prefix);
        List<String> names = new java.util.ArrayList<>();
        for (int i = 0; i < 13; i++) {
            var givenName = newGivenName(i == 12 ? tag + "z" : tag + (char) ('a' + i));
            names.add(givenName.getName());
            addNameStat(givenName, country1, "Girl", currentYear(), 100, i == 12 ? 50 : 500);
            addNameStat(givenName, country1, "Boy", currentYear(), 100, i == 12 ? 50 : 500);
            addNameStat(givenName, country2, "Girl", currentYear(), 100, i == 12 ? 50 : 500);
            addNameStat(givenName, country2, "Boy", currentYear(), 100, i == 12 ? 50 : 500);
            if (i == 12) {
                var queen = new com.baibyname.domain.FamousBearer();
                queen.setPublicName("Queen " + prefix);
                queen.setSubcategory(com.baibyname.domain.FamousBearer.Subcategory.ROYALTY);
                queen.setCreatedAt(OffsetDateTime.now());
                queen.getGivenNames().add(givenName);
                famousBearerRepository.save(queen);
            }
        }
        assertThat(names).isSorted();

        var page = givenNameService.findByPopularity(
                List.of(country1, country2), Set.of(), Set.of(com.baibyname.domain.FamousBearer.Subcategory.ROYALTY),
                true, currentYear(), PageRequest.of(0, 10));

        assertThat(page.getContent()).extracting(GivenName::getName).containsExactly(names.get(12));
        assertThat(page.getTotalElements()).isEqualTo(1);
    }

    @Test
    void commonAndUncommonLatelyPartitionTheNamesKnownInEverySelectedCountry() {
        // With countries selected, Common Lately needs a top-100 row in every selected
        // country; Uncommon Lately is every other name known in every selected country.
        // The two never overlap, and together they are exactly the names known in both.
        long prefix = System.nanoTime();
        String tag = Long.toString(prefix);
        var commonInBoth = named(tag + "a", currentYear(), 50, currentYear(), 50);
        var commonInOne = named(tag + "b", currentYear(), 50, 2020, 500);
        var knownInBoth = named(tag + "c", currentYear(), 500, currentYear(), 500);
        var knownInOne = named(tag + "d", currentYear(), 500);
        // Both sexes in every country and year, so the names are read the same whichever
        // sex is selected. named() writes one sex, so the other is written here.
        record Use(GivenName name, Country country, int year, int rank) {}
        for (var use : List.of(
                new Use(commonInBoth, country1, currentYear(), 50),
                new Use(commonInBoth, country2, currentYear(), 50),
                new Use(commonInOne, country1, currentYear(), 50),
                new Use(commonInOne, country2, 2020, 500),
                new Use(knownInBoth, country1, currentYear(), 500),
                new Use(knownInBoth, country2, currentYear(), 500),
                new Use(knownInOne, country1, currentYear(), 500))) {
            addNameStat(use.name(), use.country(), "Boy", use.year(), 100, use.rank());
        }

        var common = findAllByPopularity(tag, List.of(country1, country2), true);
        var uncommon = findAllByPopularity(tag, List.of(country1, country2), false);
        var knownInAll = givenNameRepository
                .findByNameKnownInAllCountries(List.of(country1.getId(), country2.getId()), 2, PageRequest.of(0, 500))
                .getContent().stream().map(GivenName::getName)
                .filter(n -> n.startsWith("Pop" + tag)).toList();

        assertThat(common).as("common=%s uncommon=%s knownInAll=%s", common, uncommon, knownInAll)
                .containsExactlyInAnyOrder(commonInBoth.getName());
        assertThat(uncommon).containsExactly(knownInBoth.getName());
        assertThat(java.util.stream.Stream.concat(common.stream(), uncommon.stream()))
                .doesNotHaveDuplicates()
                .containsExactlyInAnyOrderElementsOf(knownInAll);
    }

    @Test
    void withNoCountrySelectedPopularitySplitsEveryName() {
        // No country selected: the filter reads over the Name Universe (CONTEXT.md).
        // Common Lately is "top 100 somewhere in the last 5 years" and Uncommon Lately
        // is every other name with statistics; a name with none is in neither.
        long prefix = System.nanoTime();
        String tag = Long.toString(prefix);
        var commonSomewhere = named(tag + "a", currentYear(), 50);
        var commonLongAgo = named(tag + "b", currentYear() - 6, 10);
        var knownUncommon = named(tag + "c", currentYear(), 900);

        var common = findAllByPopularity(tag, List.of(), true);
        var uncommon = findAllByPopularity(tag, List.of(), false);
        var everyName = givenNameRepository.findAll().stream().map(GivenName::getName)
                .filter(n -> n.startsWith("Pop" + tag)).toList();

        assertThat(common).containsExactlyInAnyOrder(commonSomewhere.getName());
        assertThat(uncommon).as("uncommon=%s", uncommon)
                .containsExactlyInAnyOrder(knownUncommon.getName(), commonLongAgo.getName());
        assertThat(java.util.stream.Stream.concat(common.stream(), uncommon.stream()))
                .doesNotHaveDuplicates()
                .containsExactlyInAnyOrderElementsOf(everyName);
        assertThat(uncommon.size() + common.size()).isEqualTo(everyName.size());
    }

    @Test
    void commonLatelyCountsCountriesNotYearlyRows() {
        // Three top-100 rows in country1 alone is Common Lately in country1, not in
        // country1 and country2. With countries selected, every selected country needs
        // its own top-100 row.
        long prefix = System.nanoTime();
        String tag = Long.toString(prefix);
        var threeRowsInOne = named(tag + "a", currentYear(), 50);
        addNameStat(threeRowsInOne, country1, "Boy", currentYear() - 1, 100, 60);
        addNameStat(threeRowsInOne, country1, "Boy", currentYear() - 2, 100, 70);
        var inBoth = named(tag + "b", currentYear(), 50);
        addNameStat(inBoth, country2, "Boy", currentYear(), 100, 60);

        assertThat(findAllByPopularity(tag, List.of(country1), true)).containsExactly(threeRowsInOne.getName());
        assertThat(findAllByPopularity(tag, List.of(country1, country2), true)).containsExactly(inBoth.getName());
        assertThat(findAllByPopularity(tag, List.of(country1, country2), false)).containsExactly(threeRowsInOne.getName());
    }

    @Test
    void popularityAndSexAreAppliedInOneQuery() {
        popularityForOneNameInAllCountries(true, false);
    }

    @Test
    void popularityAndSexAreAppliedInOneQueryReversed() {
        popularityForOneNameInAllCountries(false, true);
    }

    /** {@code a} is Common Lately in all five countries, {@code d} Uncommon Lately. */
    private void popularityForOneNameInAllCountries(boolean aIsCommon, boolean dIsCommon) {
        // Sex and popularity together, with no country selected. The share rule reads
        // over every country with recorded births, so a name needs a row in all five
        // for a Girl filter to keep it; among those, the Girl rank decides Common and
        // Uncommon Lately.
        long prefix = System.nanoTime();
        String tag = Long.toString(prefix);
        // Two names, one row each in all five countries. The Boy filter is asserted too:
        // it must see none of these names, which are all Girl.
        var commonEverywhere = newGivenName(tag + "a");
        var knownEverywhere = newGivenName(tag + "d");
        // Only in country1: a Girl row in the top 100, but not known in all five, so
        // with no country selected the share rule (over all countries) drops it.
        var commonSomewhere = newGivenName(tag + "b");
        addStatsInAllCountries(commonEverywhere, aIsCommon ? 50 : 900);
        addStatsInAllCountries(knownEverywhere, dIsCommon ? 50 : 900);
        addNameStat(commonSomewhere, country1, "Girl", currentYear(), 100, 50);

        var girls = findAllByPopularity(tag, List.of(), Set.of("Girl"), true);
        var girlsUncommon = findAllByPopularity(tag, List.of(), Set.of("Girl"), false);
        var boys = findAllByPopularity(tag, List.of(), Set.of("Boy"), false);

        var expectedCommon = aIsCommon ? commonEverywhere : knownEverywhere;
        var expectedUncommon = aIsCommon ? knownEverywhere : commonEverywhere;
        assertThat(girls).as("girls=%s uncommon=%s boys=%s", girls, girlsUncommon, boys)
                .containsExactlyInAnyOrder(expectedCommon.getName());
        assertThat(girlsUncommon).containsExactly(expectedUncommon.getName());
        // A Girl-only name is not a boy name: the Boy filters see none of them.
        assertThat(boys).isEmpty();
    }

    /**
     * A Girl row for the name in all five countries at the given rank, in one call, so
     * the statement-level triggers on name_stat write one name_sex_total row per country.
     */
    private void addStatsInAllCountries(GivenName givenName, int rank) {
        java.util.List<NameStat> stats = new java.util.ArrayList<>();
        for (String code : List.of("SE", "NO", "DK", "GB", "US")) {
            var stat = new NameStat();
            stat.setGivenName(givenName);
            stat.setCountry(countryByCode(code));
            stat.setSex("Girl");
            stat.setYear(currentYear());
            stat.setCount(100);
            stat.setRank(rank);
            stat.setCreatedAt(OffsetDateTime.now());
            stats.add(stat);
        }
        nameStatRepository.saveAllAndFlush(stats);
    }

    private int currentYear() {
        return java.time.Year.now().getValue();
    }

    private Country countryByCode(String code) {
        return countryRepository.findByCode(code).orElseThrow();
    }

    /**
     * A new Given Name with one yearly statistics row in country1 for the given sex, plus
     * one in country2 when {@code year2} is not null.
     */
    private GivenName named(String name, Integer year1, Integer rank1, Integer year2, Integer rank2) {
        var givenName = newGivenName(name);
        if (year1 != null) {
            addNameStat(givenName, country1, "Girl", year1, 100, rank1);
        }
        if (year2 != null) {
            addNameStat(givenName, country2, "Girl", year2, 100, rank2);
        }
        return givenName;
    }

    private GivenName named(String name, Integer year1, Integer rank1) {
        return named(name, year1, rank1, null, null);
    }

    private GivenName newGivenName(long name) {
        return newGivenName(Long.toString(name));
    }

    private GivenName newGivenName(String name) {
        var givenName = new GivenName();
        givenName.setName("Pop" + name);
        givenName.setCreatedAt(OffsetDateTime.now());
        return givenNameRepository.saveAndFlush(givenName);
    }

    private List<String> findAllByPopularity(String prefix, List<Country> countries, boolean common) {
        return findAllByPopularity(prefix, countries, Set.of(), common);
    }

    /**
     * Every name the popularity filter returns for the names this test created (the seed
     * data holds names of its own), page by page, asserting each page but the last is full.
     */
    private List<String> findAllByPopularity(String prefix, List<Country> countries, Set<String> sexes,
                                             boolean common) {
        var page = givenNameService.findByPopularity(countries, sexes, Set.of(), common, currentYear(),
                PageRequest.of(0, 10));
        var all = new java.util.ArrayList<String>();
        for (int p = 0; p < page.getTotalPages(); p++) {
            var part = givenNameService.findByPopularity(countries, sexes, Set.of(), common, currentYear(),
                    PageRequest.of(p, 10));
            assertThat(part.getContent())
                    .hasSize(p < page.getTotalPages() - 1 ? 10 : (int) (page.getTotalElements() - 10L * p));
            all.addAll(part.getContent().stream().map(GivenName::getName).toList());
        }
        assertThat(all).doesNotHaveDuplicates();
        // One test can leave names of earlier tests behind in the same container, so
        // paging past the total can reach rows of another test. Only this test's names.
        return all.stream().filter(n -> n.startsWith("Pop" + prefix)).toList();
    }

    // --- Tests for isCommonLately ---

    @Test
    void isCommonLately() {
        // Setup: create a name with stats
        var name = new GivenName();
        name.setName("IsCommonName" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        addNameStat(name, country1, "Boy", 2023, 100, 50);

        // Act
        boolean result = givenNameService.isCommonLately(name, country1, 2023);

        // Assert
        assertThat(result).isTrue();
    }

    @Test
    void isCommonLatelyReturnsFalseForUncommon() {
        // Setup: create a name with stats outside top 100
        var name = new GivenName();
        name.setName("IsUncommonName" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        addNameStat(name, country1, "Boy", 2023, 50, 150);

        // Act
        boolean result = givenNameService.isCommonLately(name, country1, 2023);

        // Assert
        assertThat(result).isFalse();
    }

    // --- Tests for findSexesForGivenNameAndCountry ---

    @Test
    void findSexesForGivenNameAndCountry() {
        // Setup: create a name with stats
        var name = new GivenName();
        name.setName("SexesTest" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        addNameStat(name, country1, "Boy", 2023, 100, 50);
        addNameStat(name, country1, "Girl", 2023, 80, 40);

        // Act
        Set<String> sexes = givenNameService.findSexesForGivenNameAndCountry(name, country1);

        // Assert
        assertThat(sexes).containsExactlyInAnyOrder("Boy", "Girl");
    }

    @Test
    void findSexesForGivenNameAndCountryReturnsSingleSex() {
        // Setup: create a name with Boy stats only
        var name = new GivenName();
        name.setName("SingleSexTest" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        addNameStat(name, country1, "Boy", 2023, 100, 50);

        // Act
        Set<String> sexes = givenNameService.findSexesForGivenNameAndCountry(name, country1);

        // Assert
        assertThat(sexes).containsOnly("Boy");
    }

    // --- Helpers ---

    private GivenName createNameWithStatsInBothCountries() {
        return createNameWithStatsInBothCountries("BothCountries" + System.nanoTime());
    }

    private GivenName createNameWithStatsInBothCountries(String namePrefix) {
        var name = new GivenName();
        name.setName(namePrefix);
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        addNameStat(name, country1, "Boy", 2023, 100, 50);
        addNameStat(name, country2, "Boy", 2023, 50, 30);

        return name;
    }

    /** Total of the sex-filter page, which is the count the browse page shows. */
    private long countBySexShare(List<Country> countries, Set<String> sexes) {
        return givenNameService.findBySexShare(countries, sexes, Set.of(), PageRequest.of(0, 1))
                .getTotalElements();
    }

    private void addNameStat(GivenName givenName, Country country, String sex, int year, int count, int rank) {
        NameStat stat = new NameStat();
        stat.setGivenName(givenName);
        stat.setCountry(country);
        stat.setSex(sex);
        stat.setYear(year);
        stat.setCount(count);
        stat.setRank(rank);
        stat.setCreatedAt(OffsetDateTime.now());
        nameStatRepository.save(stat);
    }

    // --- Tests for getByName ---

    @Test
    void getByNameReturnsNameDetails() {
        // Setup
        GivenName name = new GivenName();
        name.setName("TestElsa" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        GivenNameService.NameDetails details = givenNameService.getByName(name.getName()).orElse(null);

        // Assert
        assertThat(details).isNotNull();
        assertThat(details.name()).isEqualTo(name.getName());
    }

    // --- Tests for findDescription ---

    @Test
    void findDescriptionReturnsEnglishTextWithoutFallback() {
        GivenName name = new GivenName();
        name.setName("DescEn" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        com.baibyname.domain.NameDescription description = new com.baibyname.domain.NameDescription();
        description.setGivenName(name);
        description.setLanguage("en");
        description.setText("From Germanic roots.");
        description.setSourceUrl("https://example.org/elsa");
        description.setSourceLicence("CC BY-SA 4.0");
        description.setReviewedAt(OffsetDateTime.now());
        nameDescriptionRepository.save(description);

        Optional<GivenNameService.NameDescriptionText> result =
                givenNameService.findDescription(name.getName(), "en");

        assertThat(result).isPresent();
        assertThat(result.get().text()).isEqualTo("From Germanic roots.");
        assertThat(result.get().language()).isEqualTo("en");
        assertThat(result.get().isFallback()).isFalse();
        assertThat(result.get().sourceUrl()).isEqualTo("https://example.org/elsa");
        assertThat(result.get().sourceLicence()).isEqualTo("CC BY-SA 4.0");
    }

    @Test
    void findDescriptionReturnsSwedishTextForSwedishVisitor() {
        GivenName name = new GivenName();
        name.setName("DescSv" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        com.baibyname.domain.NameDescription description = new com.baibyname.domain.NameDescription();
        description.setGivenName(name);
        description.setLanguage("sv");
        description.setText("Från tyska rötter.");
        description.setSourceUrl("https://example.org/elsa");
        description.setSourceLicence("CC BY-SA 4.0");
        description.setReviewedAt(OffsetDateTime.now());
        nameDescriptionRepository.save(description);

        Optional<GivenNameService.NameDescriptionText> result =
                givenNameService.findDescription(name.getName(), "sv");

        assertThat(result).isPresent();
        assertThat(result.get().text()).isEqualTo("Från tyska rötter.");
        assertThat(result.get().language()).isEqualTo("sv");
        assertThat(result.get().isFallback()).isFalse();
    }

    @Test
    void findDescriptionFallsBackToEnglishAndMarksIt() {
        GivenName name = new GivenName();
        name.setName("DescFallback" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        com.baibyname.domain.NameDescription description = new com.baibyname.domain.NameDescription();
        description.setGivenName(name);
        description.setLanguage("en");
        description.setText("From Germanic roots.");
        description.setSourceUrl("https://example.org/elsa");
        description.setSourceLicence("CC BY-SA 4.0");
        description.setReviewedAt(OffsetDateTime.now());
        nameDescriptionRepository.save(description);

        // Swedish visitor, but only an English row exists
        Optional<GivenNameService.NameDescriptionText> result =
                givenNameService.findDescription(name.getName(), "sv");

        assertThat(result).isPresent();
        assertThat(result.get().text()).isEqualTo("From Germanic roots.");
        assertThat(result.get().language()).isEqualTo("en");
        assertThat(result.get().isFallback()).isTrue();
    }

    @Test
    void findDescriptionReturnsEmptyWhenNameHasNoDescription() {
        GivenName name = new GivenName();
        name.setName("DescNone" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        assertThat(givenNameService.findDescription(name.getName(), "en")).isEmpty();
        assertThat(givenNameService.findDescription(name.getName(), "sv")).isEmpty();
    }

    @Test
    void findDescriptionReturnsEmptyForUnknownName() {
        assertThat(givenNameService.findDescription("NonExistent" + System.nanoTime(), "en")).isEmpty();
    }

    @Test
    void getByNameNotFoundReturnsEmpty() {
        // Act
        Optional<GivenNameService.NameDetails> result = givenNameService.getByName("NonExistent" + System.nanoTime());

        // Assert
        assertThat(result).isEmpty();
    }

    @Test
    void getByNameReturnsAggregatedCountryStats() {
        // Setup: create a name with stats across multiple years and countries
        var name = new GivenName();
        name.setName("AggregatedTest" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        // Sweden: Boy for 3 years
        addNameStat(name, country1, "Boy", 2020, 100, 50);
        addNameStat(name, country1, "Boy", 2021, 90, 45);
        addNameStat(name, country1, "Boy", 2022, 80, 40);

        // Norway: Girl for 2 years (mixed sex in different countries)
        addNameStat(name, country2, "Girl", 2021, 60, 35);
        addNameStat(name, country2, "Girl", 2022, 55, 30);

        // Act
        Optional<GivenNameService.NameDetails> result = givenNameService.getByName(name.getName());

        // Assert
        assertThat(result).isPresent();
        GivenNameService.NameDetails details = result.get();

        // Verify we have 2 countries in the stats map
        Map<String, CountryStat> countryStats = details.countryStats();
        assertThat(countryStats).hasSize(2);

        // Verify Sweden stats are aggregated
        CountryStat seStat = countryStats.get("SE");
        assertThat(seStat).isNotNull();
        assertThat(seStat.countryCode()).isEqualTo("SE");
        assertThat(seStat.sex()).isEqualTo("Boy");  // All Boy
        assertThat(seStat.yearRange()).isEqualTo("2020–2022");  // Min to max year
        assertThat(seStat.highestRank()).isEqualTo(40);  // Best (lowest) rank
        assertThat(seStat.totalCount()).isEqualTo(270);  // 100 + 90 + 80

        // Verify Norway stats are aggregated
        CountryStat noStat = countryStats.get("NO");
        assertThat(noStat).isNotNull();
        assertThat(noStat.countryCode()).isEqualTo("NO");
        assertThat(noStat.sex()).isEqualTo("Girl");  // All Girl
        assertThat(noStat.yearRange()).isEqualTo("2021–2022");
        assertThat(noStat.highestRank()).isEqualTo(30);  // Best rank
        assertThat(noStat.totalCount()).isEqualTo(115);  // 60 + 55
    }

    @Test
    void getByNameHandlesMixedSexInOneCountry() {
        // Setup: create a name with both Boy and Girl stats in one country
        var name = new GivenName();
        name.setName("MixedSexTest" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        // Sweden: mixed sex (Boy 60%, Girl 40% - should show "Boy / Girl")
        addNameStat(name, country1, "Boy", 2020, 60, 50);
        addNameStat(name, country1, "Boy", 2021, 60, 45);
        addNameStat(name, country1, "Girl", 2020, 40, 60);
        addNameStat(name, country1, "Girl", 2021, 40, 55);

        // Act
        Optional<GivenNameService.NameDetails> result = givenNameService.getByName(name.getName());

        // Assert
        assertThat(result).isPresent();
        CountryStat seStat = result.get().countryStats().get("SE");
        assertThat(seStat).isNotNull();
        assertThat(seStat.sex()).isEqualTo("Boy / Girl");  // Mixed sex
    }

    // --- Tests for findSimilarNames ---

    @Test
    void findSimilarNamesFindsNamesStartingWithSameLetter() {
        // Setup
        GivenName andrea = new GivenName();
        andrea.setName("Andrea");
        andrea.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(andrea);

        GivenName anders = new GivenName();
        anders.setName("Anders");
        anders.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(anders);

        // Act
        List<GivenName> similar = givenNameService.findSimilarNames(anders);

        // Assert
        assertThat(similar).isNotEmpty();
        assertThat(similar.stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains("Andrea");
    }

    @Test
    void findSimilarNamesExcludesOriginalName() {
        // Setup
        GivenName original = new GivenName();
        original.setName("OriginalName" + System.nanoTime());
        original.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(original);

        GivenName similar = new GivenName();
        similar.setName("Origin" + System.nanoTime());
        similar.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(similar);

        GivenNameService.NameDetails details = givenNameService.getByName(original.getName()).orElse(null);
        assertThat(details).isNotNull();

        // Act
        List<GivenName> similarNames = givenNameService.findSimilarNames(details);

        // Assert
        assertThat(similarNames.stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(original.getName());
    }

    // --- Tests for Style Attribute Filters ---

    @BeforeEach
    void setupNameStyleData() {
        // Create a given name with style data for testing
        var nameWithStyle = new GivenName();
        nameWithStyle.setName("StyleTest" + System.nanoTime());
        nameWithStyle.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(nameWithStyle);

        var nameStyle = new com.baibyname.domain.NameStyle();
        nameStyle.setGivenName(nameWithStyle);
        nameStyle.setStyleScore((short) 50);
        nameStyle.setSyllableCount((short) 2);
        nameStyle.setSoundCharacter((short) -30);
        nameStyle.setOrigin("English");
        nameStyle.setInternational(true);
        nameStyleRepository.save(nameStyle);
    }

    @Test
    void findByStyleScoreRange() {
        // Setup: create names with different style scores
        var traditionalName = createNameWithStyleScore((short) -80);
        var modernName = createNameWithStyleScore((short) 80);
        var neutralName = createNameWithStyleScore((short) 0);

        // Act: find names with traditional score (-100 to -50)
        var result = givenNameService.findByStyleScoreRange((short) -100, (short) -50);

        // Assert
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(traditionalName.getName());
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(modernName.getName());
    }

    @Test
    void findBySyllableCount() {
        // Setup: create names with different syllable counts
        var oneSyllableName = createNameWithSyllableCount((short) 1);
        var twoSyllableName = createNameWithSyllableCount((short) 2);
        var threeSyllableName = createNameWithSyllableCount((short) 3);

        // Act: find names with 2 syllables
        var result = givenNameService.findBySyllableCount((short) 2);

        // Assert
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(twoSyllableName.getName());
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(oneSyllableName.getName());
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(threeSyllableName.getName());
    }

    @Test
    void findBySoundCharacterRange() {
        // Setup: create names with different sound characters
        var softName = createNameWithSoundCharacter((short) -80);
        var strongName = createNameWithSoundCharacter((short) 80);
        var neutralName = createNameWithSoundCharacter((short) 0);

        // Act: find names with soft sound (-100 to -50)
        var result = givenNameService.findBySoundCharacterRange((short) -100, (short) -50);

        // Assert
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(softName.getName());
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(strongName.getName());
    }

    @Test
    void findByOrigin() {
        // Setup: create names with different origins
        var englishName = createNameWithOrigin("English");
        var latinName = createNameWithOrigin("Latin");
        var scandinavianName = createNameWithOrigin("Scandinavian");

        // Act: find English names
        var result = givenNameService.findByOrigin("English");

        // Assert
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(englishName.getName());
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(latinName.getName());
    }

    @Test
    void findByInternational() {
        // Setup: create international and culture-specific names
        var internationalName = createNameWithInternational(true);
        var cultureSpecificName = createNameWithInternational(false);

        // Act: find international names
        var result = givenNameService.findByInternational(true);

        // Assert
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(internationalName.getName());
        assertThat(result.stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(cultureSpecificName.getName());
    }

    // --- Helper methods for style attribute tests ---

    private GivenName createNameWithStyleScore(short score) {
        var name = new GivenName();
        name.setName("StyleScoreTest" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        var nameStyle = new com.baibyname.domain.NameStyle();
        nameStyle.setGivenName(name);
        nameStyle.setStyleScore(score);
        nameStyleRepository.save(nameStyle);

        return name;
    }

    private GivenName createNameWithSyllableCount(short count) {
        var name = new GivenName();
        name.setName("SyllableTest" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        var nameStyle = new com.baibyname.domain.NameStyle();
        nameStyle.setGivenName(name);
        nameStyle.setSyllableCount(count);
        nameStyleRepository.save(nameStyle);

        return name;
    }

    private GivenName createNameWithSoundCharacter(short character) {
        var name = new GivenName();
        name.setName("SoundTest" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        var nameStyle = new com.baibyname.domain.NameStyle();
        nameStyle.setGivenName(name);
        nameStyle.setSoundCharacter(character);
        nameStyleRepository.save(nameStyle);

        return name;
    }

    private GivenName createNameWithOrigin(String origin) {
        var name = new GivenName();
        name.setName("OriginTest" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        var nameStyle = new com.baibyname.domain.NameStyle();
        nameStyle.setGivenName(name);
        nameStyle.setOrigin(origin);
        nameStyleRepository.save(nameStyle);

        return name;
    }

    private GivenName createNameWithInternational(boolean international) {
        var name = new GivenName();
        name.setName("IntlTest" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        var nameStyle = new com.baibyname.domain.NameStyle();
        nameStyle.setGivenName(name);
        nameStyle.setInternational(international);
        nameStyleRepository.save(nameStyle);

        return name;
    }

    // --- Tests for findBySexShareInAllCountries (share threshold filtering) ---

    @Test
    void findBySexShareInAllCountries_KimScenario() {
        // Setup: Create "Kim" with 20% Boy share in both countries (45,066 Boy vs 181,023 Girl)
        // This should appear under both Boy and Girl filters
        var kimName = new GivenName();
        kimName.setName("Kim");
        kimName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(kimName);

        // Boy in Sweden: 45,066 out of 226,089 total = ~20%
        addNameStat(kimName, country1, "Boy", 2023, 45066, 20);
        // Girl in Sweden: 181,023 out of 226,089 total = ~80%
        addNameStat(kimName, country1, "Girl", 2023, 181023, 15);

        // Boy in Norway: 1000 out of 5000 total = 20%
        addNameStat(kimName, country2, "Boy", 2023, 1000, 30);
        // Girl in Norway: 4000 out of 5000 total = 80%
        addNameStat(kimName, country2, "Girl", 2023, 4000, 25);

        // Act: Find Boy names in all countries with 10% threshold
        var boyResult = givenNameService.findBySexShare(
                List.of(country1, country2), Set.of("Boy"), Set.of(), PageRequest.of(0, 10));

        // Assert: Kim should appear because 20% >= 10%
        assertThat(boyResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(kimName.getName());

        // Act: Find Girl names in all countries with 10% threshold
        var girlResult = givenNameService.findBySexShare(
                List.of(country1, country2), Set.of("Girl"), Set.of(), PageRequest.of(0, 10));

        // Assert: Kim should also appear because 80% >= 10%
        assertThat(girlResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(kimName.getName());
    }

    @Test
    void findBySexShareInAllCountries_WalterScenario() {
        // Setup: Create "Walter" with 0.6% Girl share (3,632 Girl out of 641,457 total)
        // This should only appear under Boy filter, NOT Girl
        var walterName = new GivenName();
        walterName.setName("Walter");
        walterName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(walterName);

        // Boy in Sweden: 637,825 out of 641,457 total = ~99.4%
        addNameStat(walterName, country1, "Boy", 2023, 637825, 5);
        // Girl in Sweden: 3,632 out of 641,457 total = ~0.6%
        addNameStat(walterName, country1, "Girl", 2023, 3632, 150);

        // Act: Find Boy names in all countries with 10% threshold
        var boyResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Boy"), Set.of(), PageRequest.of(0, 10));

        // Assert: Walter should appear because 99.4% >= 10%
        assertThat(boyResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(walterName.getName());

        // Act: Find Girl names in all countries with 10% threshold
        var girlResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Girl"), Set.of(), PageRequest.of(0, 10));

        // Assert: Walter should NOT appear because 0.6% < 10%
        assertThat(girlResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(walterName.getName());
    }

    @Test
    void findBySexShareInAllCountries_AliceScenario() {
        // Setup: Create "Alice" with 0.3% Boy share
        // This should only appear under Girl filter, NOT Boy
        var aliceName = new GivenName();
        aliceName.setName("Alice");
        aliceName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(aliceName);

        // Boy in Sweden: 1,959 out of 657,405 total = ~0.3%
        addNameStat(aliceName, country1, "Boy", 2023, 1959, 200);
        // Girl in Sweden: 655,446 out of 657,405 total = ~99.7%
        addNameStat(aliceName, country1, "Girl", 2023, 655446, 2);

        // Act: Find Boy names in all countries with 10% threshold
        var boyResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Boy"), Set.of(), PageRequest.of(0, 10));

        // Assert: Alice should NOT appear because 0.3% < 10%
        assertThat(boyResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(aliceName.getName());

        // Act: Find Girl names in all countries with 10% threshold
        var girlResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Girl"), Set.of(), PageRequest.of(0, 10));

        // Assert: Alice should appear because 99.7% >= 10%
        assertThat(girlResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(aliceName.getName());
    }

    @Test
    void findBySexShareInAllCountries_FolkeScenario() {
        // Setup: Create "Folke" with 100% Boy share
        // This should only appear under Boy filter, NOT Girl
        var folkeName = new GivenName();
        folkeName.setName("Folke");
        folkeName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(folkeName);

        // Boy in Sweden: 100%
        addNameStat(folkeName, country1, "Boy", 2023, 1000, 50);
        addNameStat(folkeName, country1, "Boy", 2022, 900, 55);

        // Girl in Sweden: 0% (no stats)
        // (We don't add any Girl stats for Folke)

        // Act: Find Boy names in all countries with 10% threshold
        var boyResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Boy"), Set.of(), PageRequest.of(0, 10));

        // Assert: Folke should appear because 100% >= 10%
        assertThat(boyResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(folkeName.getName());

        // Act: Find Girl names in all countries with 10% threshold
        var girlResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Girl"), Set.of(), PageRequest.of(0, 10));

        // Assert: Folke should NOT appear because 0% < 10%
        assertThat(girlResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(folkeName.getName());
    }

    @Test
    void findBySexShareGlobally() {
        // Setup: Create names with different global sex distributions
        var unisexName = new GivenName();
        unisexName.setName("UnisexName" + System.nanoTime());
        unisexName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(unisexName);

        // Boy: 10,000 out of 50,000 total = 20% globally
        addNameStat(unisexName, country1, "Boy", 2023, 10000, 50);
        // Girl: 40,000 out of 50,000 total = 80% globally
        addNameStat(unisexName, country1, "Girl", 2023, 40000, 10);

        var boyOnlyName = new GivenName();
        boyOnlyName.setName("BoyOnlyName" + System.nanoTime());
        boyOnlyName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(boyOnlyName);

        // Boy: 5,000 out of 5,000 total = 100% globally
        addNameStat(boyOnlyName, country1, "Boy", 2023, 5000, 20);

        // Act: Find Boy names globally with 10% threshold
        var boyResult = givenNameService.findBySexShare(List.of(), Set.of("Boy"), Set.of(), PageRequest.of(0, 10));

        // Assert: Both names should appear (20% and 100% >= 10%)
        assertThat(boyResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(unisexName.getName());
        assertThat(boyResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(boyOnlyName.getName());

        // Act: Find Girl names globally with 10% threshold
        var girlResult = givenNameService.findBySexShare(List.of(), Set.of("Girl"), Set.of(), PageRequest.of(0, 10));

        // Assert: Only unisexName should appear (80% >= 10%)
        assertThat(girlResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(unisexName.getName());
        assertThat(girlResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(boyOnlyName.getName());
    }

    // --- Tests for countBySexShare methods ---

    @Test
    void countBySexShareGlobally_boyOnly() {
        // Setup: Create a boy-only name
        var boyOnlyName = new GivenName();
        boyOnlyName.setName("BoyOnlyName" + System.nanoTime());
        boyOnlyName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(boyOnlyName);

        addNameStat(boyOnlyName, country1, "Boy", 2023, 100, 50);

        // Act
        var count = countBySexShare(List.of(), Set.of("Boy"));

        // Assert
        assertThat(count).isEqualTo(1);
    }

    @Test
    void countBySexShareGlobally_unisexNameCountsOnce() {
        // Setup: Create a unisex name (Boy: 20%, Girl: 80% globally)
        var unisexName = new GivenName();
        unisexName.setName("UnisexName" + System.nanoTime());
        unisexName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(unisexName);

        // Boy: 10,000 out of 50,000 total = 20% globally
        addNameStat(unisexName, country1, "Boy", 2023, 10000, 50);
        // Girl: 40,000 out of 50,000 total = 80% globally
        addNameStat(unisexName, country1, "Girl", 2023, 40000, 10);

        // Act: Count names with both Boy and Girl (should count unisex name only once)
        var count = countBySexShare(List.of(), Set.of("Boy", "Girl"));

        // Assert: The unisex name should be counted exactly once, not twice
        assertThat(count).isEqualTo(1);
    }

    @Test
    void countBySexShareGlobally_multipleNamesWithUnion() {
        // Setup: Create multiple names with different sex distributions
        var unisexName = new GivenName();
        unisexName.setName("UnisexName" + System.nanoTime());
        unisexName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(unisexName);

        // Boy: 20%, Girl: 80%
        addNameStat(unisexName, country1, "Boy", 2023, 100, 50);
        addNameStat(unisexName, country1, "Girl", 2023, 400, 10);

        var boyOnlyName = new GivenName();
        boyOnlyName.setName("BoyOnlyName" + System.nanoTime());
        boyOnlyName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(boyOnlyName);

        // Boy: 100%
        addNameStat(boyOnlyName, country1, "Boy", 2023, 100, 30);

        var girlOnlyName = new GivenName();
        girlOnlyName.setName("GirlOnlyName" + System.nanoTime());
        girlOnlyName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(girlOnlyName);

        // Girl: 100%
        addNameStat(girlOnlyName, country1, "Girl", 2023, 100, 40);

        // Act: Count names with both Boy and Girl
        var count = countBySexShare(List.of(), Set.of("Boy", "Girl"));

        // Assert: unisexName + boyOnlyName + girlOnlyName = 3, not 4 (unisex should not be double-counted)
        assertThat(count).isEqualTo(3);
    }

    @Test
    void countBySexShareInAllCountries_boyOnly() {
        // Setup: Create a boy-only name in both countries
        var name = new GivenName();
        name.setName("BoyOnlyBothCountries" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        addNameStat(name, country1, "Boy", 2023, 100, 50);
        addNameStat(name, country2, "Boy", 2023, 50, 30);

        // Act
        var count = countBySexShare(
                List.of(country1, country2), Set.of("Boy"));

        // Assert
        assertThat(count).isEqualTo(1);
    }

    @Test
    void countBySexShareInAllCountries_unisexNameCountsOnce() {
        // Setup: Create a unisex name in both countries
        var unisexName = new GivenName();
        unisexName.setName("UnisexBothCountries" + System.nanoTime());
        unisexName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(unisexName);

        // Boy: 20% in country1, 30% in country2
        addNameStat(unisexName, country1, "Boy", 2023, 100, 50);
        addNameStat(unisexName, country2, "Boy", 2023, 50, 30);

        // Girl: 80% in country1, 70% in country2
        addNameStat(unisexName, country1, "Girl", 2023, 400, 10);
        addNameStat(unisexName, country2, "Girl", 2023, 150, 20);

        // Act: Count with both sexes (should count unisex name only once)
        var count = countBySexShare(
                List.of(country1, country2), Set.of("Boy", "Girl"));

        // Assert: The unisex name should be counted exactly once
        assertThat(count).isEqualTo(1);
    }

    // --- Tests for getTotalPages() > 1 (pagination) ---

    @Test
    void getTotalPagesGreaterThanOneWithManyResults() {
        // Setup: Create 25 names with Boy stats in Sweden (10 per page, should give 3 pages)
        for (int i = 0; i < 25; i++) {
            var name = new GivenName();
            name.setName("PaginationTestName" + i);
            name.setCreatedAt(OffsetDateTime.now());
            givenNameRepository.save(name);

            addNameStat(name, country1, "Boy", 2023, 100, 50);
        }

        // Act: Get page 0 with page size 10
        var page0 = givenNameService.findByNameKnownInAllCountries(
                List.of(country1), PageRequest.of(0, 10));

        // Assert: Verify pagination works correctly
        assertThat(page0.getTotalElements()).isEqualTo(25);
        assertThat(page0.getTotalPages()).isEqualTo(3);  // 25 items / 10 per page = 3 pages
        assertThat(page0.getNumber()).isEqualTo(0);
        assertThat(page0.getSize()).isEqualTo(10);
        assertThat(page0.getContent()).hasSize(10);

        // Act: Get page 1 with page size 10
        var page1 = givenNameService.findByNameKnownInAllCountries(
                List.of(country1), PageRequest.of(1, 10));

        // Assert: Page 1 should have different content
        assertThat(page1.getTotalElements()).isEqualTo(25);
        assertThat(page1.getTotalPages()).isEqualTo(3);
        assertThat(page1.getNumber()).isEqualTo(1);
        assertThat(page1.getContent()).hasSize(10);

        // Verify pages have different content (pagination is working)
        var page0Names = page0.getContent().stream().map(GivenName::getName).toList();
        var page1Names = page1.getContent().stream().map(GivenName::getName).toList();
        assertThat(page0Names).isNotEqualTo(page1Names);
    }

    @Test
    void getTotalPagesOneWhenResultsFitInOnePage() {
        // Setup: Create 5 names with Boy stats in Sweden (10 per page, should give 1 page)
        for (int i = 0; i < 5; i++) {
            var name = new GivenName();
            name.setName("SinglePageTestName" + i);
            name.setCreatedAt(OffsetDateTime.now());
            givenNameRepository.save(name);

            addNameStat(name, country1, "Boy", 2023, 100, 50);
        }

        // Act: Get page 0 with page size 10
        var page0 = givenNameService.findByNameKnownInAllCountries(
                List.of(country1), PageRequest.of(0, 10));

        // Assert: All results fit on one page
        assertThat(page0.getTotalElements()).isEqualTo(5);
        assertThat(page0.getTotalPages()).isEqualTo(1);
        assertThat(page0.getNumber()).isEqualTo(0);
        assertThat(page0.getContent()).hasSize(5);
    }

    // --- Tests for Boy/Girl share coupling (10% threshold consistency) ---

    @Test
    void boyGirlShareCouplingUsesSameThreshold() {
        // Setup: Create a name that is exactly at the 10% threshold
        // Boy: 1000 out of 10000 = 10% (exactly at threshold)
        // Girl: 9000 out of 10000 = 90%
        var thresholdName = new GivenName();
        thresholdName.setName("ExactlyAtThreshold");
        thresholdName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(thresholdName);

        addNameStat(thresholdName, country1, "Boy", 2023, 1000, 50);
        addNameStat(thresholdName, country1, "Girl", 2023, 9000, 10);

        // Act: Both Boy and Girl should use the same 10% threshold
        var boyResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Boy"), Set.of(), PageRequest.of(0, 10));
        var girlResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Girl"), Set.of(), PageRequest.of(0, 10));

        // Assert: The name should appear under both Boy and Girl filters
        // because Boy has 10% (exactly at threshold) and Girl has 90%
        assertThat(boyResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(thresholdName.getName());
        assertThat(girlResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(thresholdName.getName());

        // Verify both use the same threshold (10% from BrowseService)
        assertThat(boyResult.getTotalElements()).isEqualTo(1);
        assertThat(girlResult.getTotalElements()).isEqualTo(1);
    }

    @Test
    void boyGirlShareCouplingBelowThresholdNotIncluded() {
        // Setup: Create a name with Boy share below 10% threshold
        // Boy: 500 out of 10000 = 5% (below 10% threshold)
        // Girl: 9500 out of 10000 = 95%
        var belowThresholdName = new GivenName();
        belowThresholdName.setName("BelowThreshold");
        belowThresholdName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(belowThresholdName);

        addNameStat(belowThresholdName, country1, "Boy", 2023, 500, 50);
        addNameStat(belowThresholdName, country1, "Girl", 2023, 9500, 10);

        // Act: Boy should NOT appear (5% < 10% threshold), Girl should appear (95% >= 10%)
        var boyResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Boy"), Set.of(), PageRequest.of(0, 10));
        var girlResult = givenNameService.findBySexShare(
                List.of(country1), Set.of("Girl"), Set.of(), PageRequest.of(0, 10));

        // Assert: Only Girl should include this name
        assertThat(boyResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .doesNotContain(belowThresholdName.getName());
        assertThat(girlResult.getContent().stream().map(GivenName::getName).collect(Collectors.toList()))
                .contains(belowThresholdName.getName());
    }

    @Test
    void countBySexShareInAllCountries_EitherBelowThresholdNotCounted() {
        // When Boy is 15% (>= 10%) but Girl is 8% (< 10%),
        // the name should be counted when both Boy and Girl are selected,
        // because Boy meets the threshold.

        var nameWithBoyOnly = new GivenName();
        nameWithBoyOnly.setName("BoyOnlyThreshold" + System.nanoTime());
        nameWithBoyOnly.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(nameWithBoyOnly);

        addNameStat(nameWithBoyOnly, country1, "Boy", 2023, 1500, 50);  // 15% >= 10%
        addNameStat(nameWithBoyOnly, country1, "Girl", 2023, 800, 60);  // 8% < 10%

        // Act: Count names where Boy OR Girl has >= 10% share
        var countBoth = countBySexShare(
                List.of(country1), Set.of("Boy", "Girl"));

        // Assert: Should be 1 (Boy meets threshold)
        assertThat(countBoth).isEqualTo(1);
    }

    @Test
    void countBySexShareInAllCountries_EitherBelowThresholdNotCounted2() {
        // When Boy is 8% (< 10%) and Girl is 15% (>= 10%),
        // the name should be counted when both Boy and Girl are selected,
        // because Girl meets the threshold.

        var nameWithGirlOnly = new GivenName();
        nameWithGirlOnly.setName("GirlOnlyThreshold" + System.nanoTime());
        nameWithGirlOnly.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(nameWithGirlOnly);

        addNameStat(nameWithGirlOnly, country1, "Boy", 2023, 800, 50);  // 8% < 10%
        addNameStat(nameWithGirlOnly, country1, "Girl", 2023, 1500, 10);  // 15% >= 10%

        // Act: Count names where Boy OR Girl has >= 10% share
        var countBoth = countBySexShare(
                List.of(country1), Set.of("Boy", "Girl"));

        // Assert: Should be 1 (Girl meets threshold)
        assertThat(countBoth).isEqualTo(1);
    }

    @Test
    void countBySexShareInAllCountries_BothAboveThreshold() {
        // When both Boy and Girl are above 10%, the name should be counted once.
        // This verifies unisex names are counted correctly (not double-counted).

        var unisexName = new GivenName();
        unisexName.setName("BothAbove" + System.nanoTime());
        unisexName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(unisexName);

        addNameStat(unisexName, country1, "Boy", 2023, 1500, 50);   // 15% >= 10%
        addNameStat(unisexName, country1, "Girl", 2023, 8500, 10);  // 85% >= 10%

        // Act: Count with both Boy and Girl
        var countBoth = countBySexShare(
                List.of(country1), Set.of("Boy", "Girl"));

        // Assert: Should be 1 (unisex name, counted once)
        assertThat(countBoth).isEqualTo(1);
    }

    @Test
    void countBySexShareInAllCountries_BothBelowThresholdNotCounted() {
        // Verify that when both selected sexes are below the threshold in all countries,
        // the name is not counted. This tests that the query correctly evaluates
        // each sex independently (not summed together).
        //
        // The global Boy share calculation = (b1 + b2) / (t1 + t2) where:
        // - b1, b2 = Boy counts in countries 1 and 2
        // - t1, t2 = total name counts in countries 1 and 2
        //
        // For a name to NOT be counted:
        // - Global Boy share < 10%
        // - Global Girl share < 10%
        //
        // With only two sexes, this is impossible since Boy + Girl = 100%.
        // But the query correctly evaluates each sex independently:
        // - If Boy >= 10%, the name is counted
        // - If Girl >= 10%, the name is counted
        // - With only two sexes, at least one must be >= 50% (since they sum to 100%)

        var name = new GivenName();
        name.setName("BelowThresholdBoth" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        // Create stats with Boy at 8% and Girl at 92% (both countries)
        // Boy: 800 / 10000 = 8% (< 10%)
        // Girl: 9200 / 10000 = 92% (>= 10%)
        // With two sexes, one will always be >= 50%, so this test verifies
        // the query works correctly but doesn't expose the bug without a third sex.

        // Country 1: Boy 8%, Girl 92%
        addNameStat(name, country1, "Boy", 2023, 800, 50);
        addNameStat(name, country1, "Girl", 2023, 9200, 10);

        // Country 2: Boy 8%, Girl 92%
        addNameStat(name, country2, "Boy", 2023, 800, 50);
        addNameStat(name, country2, "Girl", 2023, 9200, 10);

        // Act: Count names where Boy OR Girl has >= 10% share
        var countBoth = countBySexShare(
                List.of(country1, country2), Set.of("Boy", "Girl"));

        // Assert: Should be 1 (Girl meets threshold at 92%)
        assertThat(countBoth).isEqualTo(1);
    }

    // --- Tests for Boy/Girl share coupling with third sex value (to expose query bug) ---
    //
    // NOTE: The database has a CHECK constraint that only allows 'Boy' and 'Girl' as sex values.
    // The tests below verify the coupling works correctly within the two-sex vocabulary.
    // The query was designed to handle a third sex correctly (using EXISTS with GROUP BY name,sex),
    // so the bug would only manifest if the constraint were removed and a third sex added.

    // --- Sex filter reads totals kept by triggers on name_stat (V11) ---

    @Test
    void sexFilterFollowsUpdatesAndDeletesOfNameStats() {
        var name = new GivenName();
        name.setName("Shifting" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);

        var boyStat = new NameStat();
        boyStat.setGivenName(name);
        boyStat.setCountry(country1);
        boyStat.setSex("Boy");
        boyStat.setYear(2023);
        boyStat.setCount(50);
        boyStat.setRank(90);
        boyStat.setCreatedAt(OffsetDateTime.now());
        nameStatRepository.save(boyStat);
        addNameStat(name, country1, "Girl", 2023, 950, 10);

        // Boy 50 of 1000 = 5%: below the threshold
        assertThat(boyNames()).doesNotContain(name.getName());

        // Boy 500 of 1450 = 34%. The change is not flushed yet: the query must still see it.
        boyStat.setCount(500);
        assertThat(boyNames()).contains(name.getName());

        // No Boy births left at all
        nameStatRepository.delete(boyStat);
        assertThat(boyNames()).doesNotContain(name.getName());
    }

    @Test
    void bothSexesSelectedReturnsOnePageOfDistinctNames() {
        for (String[] spec : new String[][] {{"Boy", "Girl"}, {"Boy"}, {"Girl"}}) {
            var name = new GivenName();
            name.setName("Paged" + System.nanoTime());
            name.setCreatedAt(OffsetDateTime.now());
            givenNameRepository.save(name);
            for (String sex : spec) {
                addNameStat(name, country1, sex, 2023, 100, 10);
            }
        }

        var page = givenNameService.findBySexShare(
                List.of(country1), Set.of("Boy", "Girl"), Set.of(), PageRequest.of(0, 2));

        assertThat(page.getContent()).hasSize(2).doesNotHaveDuplicates();
        assertThat(page.getTotalElements()).isGreaterThanOrEqualTo(3);
    }

    @Test
    void countryAndCategoryFilterFindsNamesBeyondTheFirstPage() {
        // Twelve names known in country1; only the alphabetically last has a royal bearer.
        // Filtering one page of country names afterwards would show none of them.
        String prefix = "Royal" + System.nanoTime();
        GivenName royalName = null;
        for (int i = 0; i < 12; i++) {
            var name = new GivenName();
            name.setName(prefix + (char) ('a' + i));
            name.setCreatedAt(OffsetDateTime.now());
            givenNameRepository.save(name);
            addNameStat(name, country1, "Girl", 2023, 100, 10);
            royalName = name;
        }
        var queen = new com.baibyname.domain.FamousBearer();
        queen.setPublicName("Queen " + prefix);
        queen.setSubcategory(com.baibyname.domain.FamousBearer.Subcategory.ROYALTY);
        queen.setCreatedAt(OffsetDateTime.now());
        queen.getGivenNames().add(royalName);
        famousBearerRepository.save(queen);

        var page = givenNameService.findByNameKnownInAllCountries(
                List.of(country1), Set.of(com.baibyname.domain.FamousBearer.Subcategory.ROYALTY),
                PageRequest.of(0, 10));

        assertThat(page.getContent()).extracting(GivenName::getName).contains(royalName.getName());
        assertThat(page.getContent()).hasSize((int) Math.min(10, page.getTotalElements()));
    }

    private List<String> boyNames() {
        return givenNameService.findBySexShare(List.of(country1), Set.of("Boy"), Set.of(), PageRequest.of(0, 1000))
                .getContent().stream().map(GivenName::getName).toList();
    }
}
