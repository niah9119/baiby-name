package com.baibyname.service;

import com.baibyname.domain.Country;
import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameStat;
import com.baibyname.repository.CountryRepository;
import com.baibyname.repository.GivenNameRepository;
import com.baibyname.repository.NameStatRepository;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.data.domain.PageRequest;
import org.springframework.test.annotation.Rollback;
import org.springframework.transaction.annotation.Transactional;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.utility.DockerImageName;

import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;

@SpringBootTest
@Testcontainers
@Transactional
@Rollback
class ScratchTest {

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
    private javax.sql.DataSource dataSource;

    @Test
    void scratch() {
        Country c1 = countryRepository.findByCode("SE").orElseThrow();
        Country c2 = countryRepository.findByCode("NO").orElseThrow();
        int year = java.time.Year.now().getValue();
        String tag = "Scr" + System.nanoTime();

        // 15 Girl names known in SE only, rank 10..24
        List<String> girls = new ArrayList<>();
        for (int i = 0; i < 15; i++) {
            var n = newGivenName(tag + (char) ('a' + i));
            girls.add(n.getName());
            stat(n, c1, "Girl", year, 100, 10 + i);
            stat(n, c1, "Boy", year, 1, 5000);
        }
        // partition-style names
        var a = newGivenName(tag + "pA");
        stat(a, c1, "Girl", year, 100, 50); stat(a, c2, "Girl", year, 100, 50);
        stat(a, c1, "Boy", year, 100, 50); stat(a, c2, "Boy", year, 100, 50);
        var c = newGivenName(tag + "pC");
        for (var n : List.of(a, c)) {
            System.out.println("SCRATCH: name=" + n.getName() + " id=" + n.getId()
                    + " totals=" + nameStatRepository.findAll().stream().filter(x -> x.getGivenName().getId().equals(n.getId()))
                    .map(x -> x.getCountry().getCode() + "/" + x.getSex() + "/" + x.getRank()).toList());
        }
        stat(c, c1, "Girl", year, 100, 500); stat(c, c2, "Girl", year, 100, 500);
        stat(c, c1, "Boy", year, 100, 500); stat(c, c2, "Boy", year, 100, 500);

        System.out.println("SCRATCH: rawCommon500=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                List.of(c1.getId()), Set.of("Girl", "Boy"), 10.0, 1, 0, year - 4, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).toList());
        System.out.println("SCRATCH: rawUncommon500=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                List.of(c1.getId()), Set.of("Girl", "Boy"), 10.0, 1, 0, 0, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).toList());
        System.out.println("SCRATCH: rawCommon500=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                List.of(c1.getId()), Set.of("Girl", "Boy"), 10.0, 1, 0, year - 4, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).toList());
        System.out.println("SCRATCH: rawUncommon500=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                List.of(c1.getId()), Set.of("Girl", "Boy"), 10.0, 1, 0, 0, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).toList());
        System.out.println("SCRATCH: countryCount=" + countryRepository.count()
                + " codes=" + countryRepository.findAll().stream().map(x -> x.getCode() + ":" + x.getId()).toList());
        var jdbc = new org.springframework.jdbc.core.JdbcTemplate(dataSource);
        System.out.println("SCRATCH: totals rows=" + jdbc.queryForList(
                "SELECT given_name_id, country_id, sex, total FROM name_sex_total WHERE given_name_id IN (SELECT id FROM given_name WHERE name LIKE ?) ORDER BY 1", "Scr%")
                .stream().map(String::valueOf).toList());
        System.out.println("SCRATCH: raw common=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                List.of(c1.getId()), Set.of("Girl", "Boy"), 10.0, 1, 0, year - 4, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).toList());
        System.out.println("SCRATCH: raw uncommon=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                List.of(c1.getId()), Set.of("Girl", "Boy"), 10.0, 1, 0, 0, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).toList());
        System.out.println("SCRATCH: pA totals rows=" + nameStatRepository.findAll().stream().filter(x -> x.getGivenName().getId().equals(a.getId()))
                .map(x -> x.getCountry().getCode() + "/" + x.getSex() + "/" + x.getYear() + "/" + x.getRank()).toList()
                + " service=" + givenNameService.findByPopularity(List.of(c1, c2), Set.of(), Set.of(), true, year, PageRequest.of(0, 10))
                .getContent().stream().map(GivenName::getName).toList());
        System.out.println("SCRATCH: pA raw=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                List.of(c1.getId(), c2.getId()), Set.of("Boy", "Girl"), 10.0, 2, 0, year - 4, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).toList());
        System.out.println("SCRATCH: knownInAll(SE,NO)=" + givenNameRepository
                .findByNameKnownInAllCountries(List.of(c1.getId(), c2.getId()), 2, PageRequest.of(0, 500))
                .getContent().stream().map(GivenName::getName).filter(n -> n.startsWith(tag)).toList());

        var page = givenNameService.findByPopularity(List.of(c1), Set.of("Girl"), Set.of(), true, year, PageRequest.of(0, 10));
        System.out.println("SCRATCH: 15 girls SE common total=" + page.getTotalElements()
                + " content=" + page.getContent().stream().filter(n -> n.getName().startsWith("Pop" + tag)).map(GivenName::getName).toList());

        System.out.println("SCRATCH: partition common(SE,NO)=" + pageNames(tag, List.of(c1, c2), true));
        System.out.println("SCRATCH: partition uncommon(SE,NO)=" + pageNames(tag, List.of(c1, c2), false));
        System.out.println("SCRATCH: noCountry common=" + pageNames(tag, List.of(), true));
        System.out.println("SCRATCH: noCountry uncommon=" + pageNames(tag, List.of(), false));
    }

    private List<String> pageNames(String tag, List<Country> countries, boolean common) {
        int year = java.time.Year.now().getValue();
        var all = new ArrayList<String>();
        var page = givenNameService.findByPopularity(countries, Set.of(), Set.of(), common, year, PageRequest.of(0, 10));
        for (int p = 0; p < page.getTotalPages(); p++) {
            all.addAll(givenNameService.findByPopularity(countries, Set.of(), Set.of(), common, year, PageRequest.of(p, 10))
                    .getContent().stream().map(GivenName::getName).toList());
        }
        return all.stream().filter(n -> n.startsWith(tag)).toList();
    }

    private GivenName newGivenName(String name) {
        var n = new GivenName();
        n.setName(name);
        n.setCreatedAt(OffsetDateTime.now());
        return givenNameRepository.saveAndFlush(n);
    }

    @org.junit.jupiter.api.Test
    void probeOrm() {
        Country c1 = countryRepository.findByCode("SE").orElseThrow();
        int year = java.time.Year.now().getValue();
        var n = newGivenName("Orm" + System.nanoTime());
        stat(n, c1, "Girl", year, 100, 10);
        // 1. EXISTS only
        q("EXISTS", "EXISTS (SELECT 1 FROM name_stat cl WHERE cl.given_name_id = " + n.getId() + " AND cl.year BETWEEN " + (year-4) + " AND " + year + " AND cl.rank <= 100 AND cl.country_id IN (1))");
        // 2. scalar = literal
        q("scalar=1", "(SELECT COUNT(DISTINCT cl.country_id) FROM name_stat cl WHERE cl.given_name_id = " + n.getId() + " AND cl.year BETWEEN " + (year-4) + " AND " + year + " AND cl.rank <= 100 AND cl.country_id IN (1)) = 1");
        // 3. NOT EXISTS AND scalar = literal
        q("NOTEXISTS AND scalar=1", "NOT EXISTS (SELECT 1 FROM name_stat cl WHERE cl.given_name_id = " + n.getId() + " AND cl.year BETWEEN " + (year-4) + " AND " + year + " AND cl.rank <= 100 AND cl.country_id IN (1)) AND (SELECT COUNT(DISTINCT t.country_id) FROM name_sex_total t WHERE t.given_name_id = " + n.getId() + " AND t.country_id IN (1)) = 1");
        // 4. NOT EXISTS OR scalar = 1
        q("NOTEXISTS OR scalar=1", "NOT EXISTS (SELECT 1 FROM name_stat cl WHERE cl.given_name_id = " + n.getId() + " AND cl.year BETWEEN " + (year-4) + " AND " + year + " AND cl.rank <= 100 AND cl.country_id IN (1)) OR (SELECT COUNT(DISTINCT t.country_id) FROM name_sex_total t WHERE t.given_name_id = " + n.getId() + " AND t.country_id IN (1)) = 1");
        // 5. the actual HQL via repository, minYear = 0
        var all = countryRepository.findAll().stream().map(Country::getId).toList();
        System.out.println("PROBE: repo no-country minYear0=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                all, Set.of("Girl", "Boy"), 10.0, all.size(), 0, 0, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).filter(x -> x.startsWith("Orm")).toList());
        System.out.println("PROBE: repo no-country minYear" + (year-4) + "=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                all, Set.of("Girl", "Boy"), 10.0, all.size(), 0, year-4, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).filter(x -> x.startsWith("Orm")).toList());
        System.out.println("PROBE: repo SE minYear0=" + givenNameRepository.findBySexSharePopularityInCountriesAndSubcategories(
                List.of(1L), Set.of("Girl", "Boy"), 10.0, 1, 0, 0, year, Set.of(), PageRequest.of(0, 500)).getContent().stream().map(GivenName::getName).filter(x -> x.startsWith("Orm")).toList());
    }

    private void q(String label, String where) {
        try {
            var list = entityManager.createNativeQuery("SELECT id FROM given_name gn WHERE " + where).getResultList();
            System.out.println("PROBE: " + label + " -> " + list.size() + " rows");
        } catch (Exception e) {
            System.out.println("PROBE: " + label + " -> ERROR " + e.getMessage());
        }
    }

    @Autowired
    jakarta.persistence.EntityManager entityManager;

    private void stat(GivenName n, Country c, String sex, int year, int count, int rank) {
        var s = new NameStat();
        s.setGivenName(n); s.setCountry(c); s.setSex(sex); s.setYear(year);
        s.setCount(count); s.setRank(rank); s.setCreatedAt(OffsetDateTime.now());
        nameStatRepository.saveAndFlush(s);
    }
}