package com.baibyname.repository;

import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameStat;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;
import java.util.List;
import java.util.Set;

@Repository
public interface NameStatRepository extends JpaRepository<NameStat, Long> {

    @Query("""
        SELECT ns FROM NameStat ns
        JOIN FETCH ns.country
        WHERE ns.givenName = :givenName
        AND ns.country IN :countries
        ORDER BY ns.country.id, ns.year DESC
        """)
    List<NameStat> findStatsForGivenNameAndCountries(
        @Param("givenName") GivenName givenName,
        @Param("countries") List<com.baibyname.domain.Country> countries);

    @Query("""
        SELECT DISTINCT ns.sex FROM NameStat ns
        WHERE ns.givenName = :givenName
        AND ns.country = :country
        """)
    Set<String> findSexesForGivenNameAndCountry(
        @Param("givenName") GivenName givenName,
        @Param("country") com.baibyname.domain.Country country);

    /**
     * The latest year each country has statistics for; {@code year} is null for a country
     * without any. One index lookup per country: grouping name_stat would read all of it.
     */
    @Query("""
        SELECT c.id AS countryId,
               (SELECT MAX(ns.year) FROM NameStat ns WHERE ns.country.id = c.id) AS year
        FROM Country c
        """)
    List<LatestYear> findLatestYears();

    interface LatestYear {
        Long getCountryId();

        Integer getYear();
    }

    /**
     * Check if a name is Common Lately in a specific country (rank <= 100 in any of last N years).
     */
    @Query("""
        SELECT COUNT(ns) > 0 FROM NameStat ns
        WHERE ns.givenName = :givenName
        AND ns.country = :country
        AND ns.year >= :minYear
        AND ns.rank <= 100
        """)
    boolean isCommonLately(
            @Param("givenName") GivenName givenName,
            @Param("country") com.baibyname.domain.Country country,
            @Param("minYear") int minYear);

    /**
     * Find all name statistics for a specific given name.
     */
    @Query("""
        SELECT ns FROM NameStat ns
        JOIN FETCH ns.country
        WHERE ns.givenName.id = :givenNameId
        ORDER BY ns.country.id, ns.year DESC
        """)
    List<NameStat> findAllByGivenNameId(@Param("givenNameId") Long givenNameId);
}
