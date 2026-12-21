package com.baibyname.repository;

import com.baibyname.domain.Country;
import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameStat;
import org.springframework.cache.annotation.CacheEvict;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import java.util.List;
import java.util.Optional;

@Repository
public interface GivenNameRepository extends JpaRepository<GivenName, Long> {

    @CacheEvict(cacheNames = "sitemapChunks", allEntries = true)
    @Override
    <S extends GivenName> S save(S entity);

    @CacheEvict(cacheNames = "sitemapChunks", allEntries = true)
    @Override
    <S extends GivenName> List<S> saveAll(Iterable<S> entities);

    @CacheEvict(cacheNames = "sitemapChunks", allEntries = true)
    @Override
    void deleteById(Long aLong);

    @CacheEvict(cacheNames = "sitemapChunks", allEntries = true)
    @Override
    void delete(GivenName entity);

    @CacheEvict(cacheNames = "sitemapChunks", allEntries = true)
    @Override
    void deleteAllById(Iterable<? extends Long> IDs);

    @CacheEvict(cacheNames = "sitemapChunks", allEntries = true)
    @Override
    void deleteAll(Iterable<? extends GivenName> entities);

    @CacheEvict(cacheNames = "sitemapChunks", allEntries = true)
    @Override
    void deleteAll();

    Optional<GivenName> findByName(String name);

    @Query("""
        SELECT gn FROM GivenName gn
        LEFT JOIN FETCH gn.famousBearers
        WHERE gn.name = :name
        """)
    Optional<GivenName> findByNameWithBearers(@Param("name") String name);

    /**
     * Find all name statistics for the given name, with country eagerly fetched.
     */
    @Query("""
        SELECT ns FROM NameStat ns
        LEFT JOIN FETCH ns.country
        WHERE ns.givenName = :givenName
        """)
    List<NameStat> findNameStatsWithCountry(@Param("givenName") GivenName givenName);

    List<GivenName> findByNameContainingIgnoreCase(String name);

    /**
     * Find names known in all given countries (intersection semantics): the name has
     * recorded births in every one of them. Reads NameSexTotal, not the yearly name_stat rows.
     */
    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING COUNT(DISTINCT t.id.countryId) = :countryCount
        )
        ORDER BY gn.name ASC
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING COUNT(DISTINCT t.id.countryId) = :countryCount
        )
        """)
    Page<GivenName> findByNameKnownInAllCountries(
            @Param("countryIds") List<Long> countryIds,
            @Param("countryCount") int countryCount,
            Pageable pageable);

    /**
     * Names known in all given countries that also have a famous bearer in one of the
     * subcategories. Both conditions are in the query, so the page and its total describe
     * the same set; filtering a page of country names afterwards showed none (as in #151).
     */
    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING COUNT(DISTINCT t.id.countryId) = :countryCount
        )
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories
        )
        ORDER BY gn.name ASC
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING COUNT(DISTINCT t.id.countryId) = :countryCount
        )
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories
        )
        """)
    Page<GivenName> findByNameKnownInAllCountriesAndSubcategories(
            @Param("countryIds") List<Long> countryIds,
            @Param("countryCount") int countryCount,
            @Param("subcategories") java.util.Set<com.baibyname.domain.FamousBearer.Subcategory> subcategories,
            Pageable pageable);

    /**
     * Count names known in all given countries (intersection semantics).
     */
    @Query("""
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING COUNT(DISTINCT t.id.countryId) = :countryCount
        )
        """)
    long countByNameKnownInAllCountries(
            @Param("countryIds") List<Long> countryIds,
            @Param("countryCount") int countryCount);

    /**
     * Find names by sex (Boy or Girl) in all given countries.
     * A name must appear with the specified sex in EVERY selected country.
     */
    @Query("""
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT ns2.givenName.id FROM NameStat ns2
            WHERE ns2.country IN :countries
            AND ns2.sex = :sex
            GROUP BY ns2.givenName.id
            HAVING COUNT(DISTINCT ns2.country) = :countryCount
        )
        ORDER BY gn.name ASC
        """)
    Page<GivenName> findBySexInAllCountries(
            @Param("countries") List<Country> countries,
            @Param("sex") String sex,
            @Param("countryCount") int countryCount,
            Pageable pageable);

    /**
     * Count names by sex (Boy or Girl) in all given countries.
     */
    @Query("""
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT ns.givenName.id FROM NameStat ns
            WHERE ns.country IN :countries
            AND ns.sex = :sex
            GROUP BY ns.givenName.id
            HAVING COUNT(DISTINCT ns.country) = :countryCount
        )
        """)
    long countBySexInAllCountries(
            @Param("countries") List<Country> countries,
            @Param("sex") String sex,
            @Param("countryCount") int countryCount);

    /*
     * Sex filter. A name is kept when the selected sexes together make up at least
     * :threshold percent of its recorded births: in the selected countries taken
     * together, or in all countries when none is selected.
     *
     * Totals come from NameSexTotal (one row per name, country and sex), not from the
     * yearly name_stat rows: the same aggregate over name_stat took over a second.
     *
     * Summing the selected sexes is the same rule as "any selected sex alone reaches the
     * threshold", because the sex column holds only Boy and Girl (CHECK constraint) and
     * the threshold is at most 50% (asserted in BrowseService): selecting both keeps every
     * name, since one of the two always has at least half. The comparison is written as a
     * multiplication so that a name whose total is zero is simply not kept.
     */

    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        ORDER BY gn.name ASC
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        """)
    Page<GivenName> findBySexShare(
            @Param("sexes") java.util.Set<String> sexes,
            @Param("threshold") double threshold,
            Pageable pageable);

    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        ORDER BY gn.name ASC
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        """)
    Page<GivenName> findBySexShareInCountries(
            @Param("countryIds") List<Long> countryIds,
            @Param("sexes") java.util.Set<String> sexes,
            @Param("threshold") double threshold,
            Pageable pageable);

    /**
     * Same as {@link #findBySexSharePopularityInCountriesAndSubcategories}, with no country
     * selected: the name must only be Common Lately somewhere (true) or Uncommon Lately
     * everywhere (false); no country membership is required either way.
     */
    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE :common = EXISTS (
            SELECT 1 FROM NameStat cl
            WHERE cl.givenName = gn AND cl.year >= :minYear AND cl.rank <= 100)
        AND gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories
        )
        ORDER BY gn.name ASC
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE :common = EXISTS (
            SELECT 1 FROM NameStat cl
            WHERE cl.givenName = gn AND cl.year >= :minYear AND cl.rank <= 100)
        AND gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories
        )
        """)
    Page<GivenName> findBySexSharePopularityAndSubcategories(
            @Param("sexes") java.util.Set<String> sexes,
            @Param("threshold") double threshold,
            @Param("common") boolean common,
            @Param("minYear") int minYear,
            @Param("subcategories") java.util.Set<com.baibyname.domain.FamousBearer.Subcategory> subcategories,
            Pageable pageable);

    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories
        )
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories
        )
        """)
    Page<GivenName> findBySexShareAndSubcategories(
            @Param("sexes") java.util.Set<String> sexes,
            @Param("threshold") double threshold,
            @Param("subcategories") java.util.Set<com.baibyname.domain.FamousBearer.Subcategory> subcategories,
            Pageable pageable);

    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories
        )
        ORDER BY gn.name ASC
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories
        )
        """)
    Page<GivenName> findBySexShareInCountriesAndSubcategories(
            @Param("countryIds") List<Long> countryIds,
            @Param("sexes") java.util.Set<String> sexes,
            @Param("threshold") double threshold,
            @Param("subcategories") java.util.Set<com.baibyname.domain.FamousBearer.Subcategory> subcategories,
            Pageable pageable);

    /**
     * Popularity filter, applied in the query together with the other filters (#171).
     * Filtering one page of names afterwards gave short or empty pages and a total
     * that counted a different set (#151 kind).
     *
     * <p>A name is Common Lately (rank &lt;= 100 in any of the last 5 years) when it has
     * such a row in <em>every</em> selected country; otherwise it is Uncommon Lately.
     * With no countries selected it must have such a row somewhere -- then the name is
     * Common Lately, and the rest of the Name Universe is Uncommon Lately.
     *
     * <p>"Known in the selected countries" for Uncommon Lately means recorded births in
     * every selected country (name_sex_total, the same source as the country filter).
     * Common Lately does not require it: Common Lately and Uncommon Lately together are
     * then exactly the Name Universe, and names with no recorded births are the
     * Uncommon Lately half of it.
     *
     * <p>{@code known} below is the "known in the selected countries" half of the rule.
     * The {@code WithoutSex} variants answer the same question with no sex filter: a name
     * is kept when it is known in every selected country (or, with no countries, simply
     * exists) and is or is not Common Lately.
     */
    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING COUNT(DISTINCT t.id.countryId) = :countryCount
        )
        OR EXISTS (
            SELECT 1 FROM NameStat ns
            WHERE ns.givenName = gn
            AND ns.year >= :minYear
            AND ns.rank <= 100
        )
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING COUNT(DISTINCT t.id.countryId) = :countryCount
        )
        OR EXISTS (
            SELECT 1 FROM NameStat ns
            WHERE ns.givenName = gn
            AND ns.year >= :minYear
            AND ns.rank <= 100
        )
        """)
    Page<GivenName> findCommonLatelyGloballyWithoutSex(
            @Param("countryIds") List<Long> countryIds,
            @Param("countryCount") int countryCount,
            @Param("minYear") int minYear,
            Pageable pageable);

    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING COUNT(DISTINCT t.id.countryId) = :countryCount
        )
        AND NOT EXISTS (
            SELECT 1 FROM NameStat ns
            WHERE ns.givenName = gn
            AND ns.year >= :minYear
            AND ns.rank <= 100
        )
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING COUNT(DISTINCT t.id.countryId) = :countryCount
        )
        AND NOT EXISTS (
            SELECT 1 FROM NameStat ns
            WHERE ns.givenName = gn
            AND ns.year >= :minYear
            AND ns.rank <= 100
        )
        """)
    Page<GivenName> findUncommonLatelyGloballyWithoutSex(
            @Param("countryIds") List<Long> countryIds,
            @Param("countryCount") int countryCount,
            @Param("minYear") int minYear,
            Pageable pageable);

    /**
     * Popularity filter combined with the sex-share rule (#171). Every condition is in
     * one query, so the page and its total describe the same set and each page is full.
     */
    @Query(value = """
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        AND (:known = EXISTS (
                SELECT 1 FROM NameStat cl
                WHERE cl.givenName = gn AND cl.year >= :minYear AND cl.rank <= 100)
             OR EXISTS (
                SELECT 1 FROM NameStat cl
                WHERE cl.givenName = gn AND cl.year >= :minYear AND cl.rank <= 100))
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories)
        ORDER BY gn.name ASC
        """, countQuery = """
        SELECT COUNT(gn) FROM GivenName gn
        WHERE gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            WHERE t.id.countryId IN :countryIds
            GROUP BY t.id.givenNameId
            HAVING SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0
                   >= :threshold * SUM(t.total)
        )
        AND (:known = EXISTS (
                SELECT 1 FROM NameStat cl
                WHERE cl.givenName = gn AND cl.year >= :minYear AND cl.rank <= 100)
             OR EXISTS (
                SELECT 1 FROM NameStat cl
                WHERE cl.givenName = gn AND cl.year >= :minYear AND cl.rank <= 100))
        AND EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories)
        """)
    Page<GivenName> findBySexSharePopularityInCountriesAndSubcategories(
            @Param("countryIds") List<Long> countryIds,
            @Param("sexes") java.util.Set<String> sexes,
            @Param("threshold") double threshold,
            @Param("common") boolean common,
            @Param("known") boolean known,
            @Param("minYear") int minYear,
            @Param("subcategories") java.util.Set<com.baibyname.domain.FamousBearer.Subcategory> subcategories,
            Pageable pageable);

    /**
     * Find all distinct sex values in the database.
     */
    @Query("SELECT DISTINCT ns.sex FROM NameStat ns ORDER BY ns.sex")
    List<String> findDistinctSexes();

    /**
     * Find names by exact name match from a collection of names.
     * Used to efficiently look up known names that appear in text
     * without loading the entire table into memory.
     *
     * @param names the collection of names to search for
     * @return list of GivenName entities whose name matches one in the collection
     */
    List<GivenName> findByNameIn(List<String> names);

    /**
     * Find all NameStats for the given GivenName IDs.
     * Used to eagerly load nameStats after the main query.
     */
    @Query("""
        SELECT ns FROM NameStat ns
        LEFT JOIN FETCH ns.country
        WHERE ns.givenName.id IN :givenNameIds
        """)
    List<NameStat> findNameStatsByGivenNameIds(@Param("givenNameIds") List<Long> givenNameIds);

    /**
     * Find a given name with its country stats and famous bearers eagerly fetched,
     * for rendering outside an open persistence session (open-in-view is disabled).
     */
    @Query("""
        SELECT DISTINCT gn FROM GivenName gn
        LEFT JOIN FETCH gn.nameStats ns
        LEFT JOIN FETCH ns.country
        LEFT JOIN FETCH gn.famousBearers
        WHERE gn.id = :id
        """)
    Optional<GivenName> findWithStatsAndBearersById(@Param("id") Long id);

    /**
     * Find names that start with the same first letter as the given name.
     */
    @Query("""
        SELECT gn FROM GivenName gn
        WHERE gn.name LIKE CONCAT(SUBSTRING(:name, 1, 1), '%')
        AND gn.id != :id
        ORDER BY gn.name ASC
        """)
    List<GivenName> findSimilarByNameStartingWith(
            @Param("name") String name,
            @Param("id") Long id);

    /**
     * Find names that share at least one country with the given name.
     * Used to find names with similar origins.
     */
    @Query("""
        SELECT gn FROM GivenName gn
        WHERE gn.id IN (
            SELECT ns.givenName.id FROM NameStat ns
            WHERE ns.country IN (
                SELECT ns2.country FROM NameStat ns2
                WHERE ns2.givenName.id = :id
            )
        )
        AND gn.id != :id
        """)
    List<GivenName> findSimilarBySharedCountries(@Param("id") Long id, Pageable pageable);

    /**
     * Find famous bearers for the given GivenName IDs.
     * Used to apply subcategory filtering.
     */
    @Query("""
        SELECT DISTINCT fb FROM FamousBearer fb
        JOIN fb.givenNames gn
        WHERE gn.id IN :givenNameIds
        """)
    List<com.baibyname.domain.FamousBearer> findFamousBearersByGivenNameIds(
            @Param("givenNameIds") List<Long> givenNameIds);

    /**
     * Count names with famous bearers in the given subcategories.
     * Used for pagination to get the true total before filtering.
     */
    @Query("""
        SELECT COUNT(DISTINCT gn) FROM GivenName gn
        JOIN gn.famousBearers nfb
        JOIN nfb.famousBearer fb
        WHERE fb.subcategory IN :subcategories
        """)
    long countByFamousBearerSubcategories(
            @Param("subcategories") java.util.Set<com.baibyname.domain.FamousBearer.Subcategory> subcategories);

    /**
     * Page of names with a famous bearer in the given subcategories.
     *
     * <p>The predicate here must stay identical to {@link #countByFamousBearerSubcategories},
     * so the reported total and the returned page describe the same set. Filtering this in
     * memory instead is what produced #151, where the page said "216 found" and listed none.
     */
    @Query("""
        SELECT DISTINCT gn FROM GivenName gn
        JOIN gn.famousBearers nfb
        JOIN nfb.famousBearer fb
        WHERE fb.subcategory IN :subcategories
        ORDER BY gn.name ASC
        """)
    Page<GivenName> findByFamousBearerSubcategories(
            @Param("subcategories") java.util.Set<com.baibyname.domain.FamousBearer.Subcategory> subcategories,
            Pageable pageable);

    /**
     * Find a chunk of all names for sitemap pagination.
     * Used to split sitemap into multiple files under the 50k URL limit.
     */
    @Query("SELECT gn.name FROM GivenName gn ORDER BY gn.name ASC")
    List<String> findAllChunk(Pageable pageable);
}
