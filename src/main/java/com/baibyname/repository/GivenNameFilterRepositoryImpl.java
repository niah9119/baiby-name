package com.baibyname.repository;

import com.baibyname.domain.GivenName;
import jakarta.persistence.EntityManager;
import jakarta.persistence.PersistenceContext;
import jakarta.persistence.TypedQuery;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageImpl;
import org.springframework.data.domain.Pageable;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Builds the browse query from the active filters. Each filter is one condition on
 * {@code gn}; the conditions are ANDed, so any combination is a single query with its
 * pagination and count in the database (#151, #171: never a predicate applied to one
 * page in memory).
 *
 * <p>Conditions:
 * <ul>
 *   <li><b>Sex share</b> — the selected sexes make up at least the threshold of the
 *       name's births, in the selected countries taken together (all countries when none
 *       is selected). Read from NameSexTotal. Summing the selected sexes equals "any
 *       selected sex alone reaches the threshold" because sex is only Boy or Girl (CHECK
 *       constraint) and the threshold is at most 50% (asserted in BrowseService).</li>
 *   <li><b>Known In</b> — the name has births in every selected country. Applied when
 *       countries are selected without a sex filter, and always for Uncommon Lately
 *       (with no country: births recorded anywhere).</li>
 *   <li><b>Category</b> — a famous bearer in one of the subcategories.</li>
 *   <li><b>Common Lately</b> — ranked in the top {@value NameFilter#COMMON_RANK} in some
 *       year of the country's own window, in every selected country; with no country, in
 *       at least one country. <b>Uncommon Lately</b> is Known In and not Common Lately, so the two
 *       split the known names with no overlap.</li>
 * </ul>
 */
class GivenNameFilterRepositoryImpl implements GivenNameFilterRepository {

    /**
     * Sex share and Known In both group the name's totals over the selected countries, so
     * they are one subquery with both tests in its HAVING. As two subqueries the planner
     * underestimated the rows and re-ran one of them per candidate (2.3 s instead of 0.2 s).
     */
    private static final String TOTALS = """
        gn.id IN (
            SELECT t.id.givenNameId FROM NameSexTotal t
            %s
            GROUP BY t.id.givenNameId
            %s
        )""";

    private static final String SEX_SHARE = """
        SUM(CASE WHEN t.id.sex IN :sexes THEN t.total ELSE 0 END) * 100.0 >= :threshold * SUM(t.total)""";

    private static final String KNOWN_IN_ALL = "COUNT(DISTINCT t.id.countryId) = :countryCount";

    private static final String CATEGORY = """
        EXISTS (
            SELECT 1 FROM gn.famousBearers nfb
            JOIN nfb.famousBearer fb
            WHERE fb.subcategory IN :subcategories
        )""";

    private static final String COMMON_IN_ALL = """
        gn.id %s (
            SELECT ns.givenName.id FROM NameStat ns
            WHERE ns.rank <= :commonRank
            AND (%s)
            GROUP BY ns.givenName.id
            HAVING COUNT(DISTINCT ns.country.id) = :countryCount
        )""";

    private static final String COMMON_ANYWHERE = """
        gn.id %s (
            SELECT ns.givenName.id FROM NameStat ns
            WHERE ns.rank <= :commonRank
            AND (%s)
        )""";

    @PersistenceContext
    private EntityManager entityManager;

    @Override
    public Page<GivenName> findByFilter(NameFilter filter, Pageable pageable) {
        Map<String, Object> params = new HashMap<>();
        String where = whereClause(filter, params);
        // Bind only what the chosen conditions use: JPA rejects unknown parameter names.
        params.keySet().removeIf(name -> !where.contains(":" + name));

        TypedQuery<GivenName> select = entityManager.createQuery(
                "SELECT gn FROM GivenName gn" + where + " ORDER BY gn.name ASC, gn.id ASC", GivenName.class);
        params.forEach(select::setParameter);
        if (pageable.isUnpaged()) {
            List<GivenName> all = select.getResultList();
            return new PageImpl<>(all, pageable, all.size());
        }
        select.setFirstResult((int) pageable.getOffset());
        select.setMaxResults(pageable.getPageSize());
        List<GivenName> content = select.getResultList();

        TypedQuery<Long> count = entityManager.createQuery(
                "SELECT COUNT(gn) FROM GivenName gn" + where, Long.class);
        params.forEach(count::setParameter);
        return new PageImpl<>(content, pageable, count.getSingleResult());
    }

    private static String whereClause(NameFilter filter, Map<String, Object> params) {
        boolean byCountry = !filter.countryIds().isEmpty();
        if (byCountry) {
            params.put("countryIds", filter.countryIds());
            params.put("countryCount", (long) filter.countryIds().size());
        }

        List<String> conditions = new ArrayList<>();
        boolean uncommon = filter.popularity() == NameFilter.Popularity.UNCOMMON_LATELY;
        List<String> totalsTests = new ArrayList<>();
        if (!filter.sexes().isEmpty()) {
            totalsTests.add(SEX_SHARE);
            params.put("sexes", filter.sexes());
            params.put("threshold", filter.shareThreshold());
        }
        if (byCountry && (filter.sexes().isEmpty() || uncommon)) {
            totalsTests.add(KNOWN_IN_ALL);
        }
        // Uncommon Lately with no country and no sex still needs births recorded somewhere.
        if (!totalsTests.isEmpty() || uncommon) {
            conditions.add(TOTALS.formatted(
                    byCountry ? "WHERE t.id.countryId IN :countryIds" : "",
                    totalsTests.isEmpty() ? "" : "HAVING " + String.join(" AND ", totalsTests)));
        }

        if (!filter.subcategories().isEmpty()) {
            conditions.add(CATEGORY);
            params.put("subcategories", filter.subcategories());
        }

        if (filter.popularity() != NameFilter.Popularity.ANY) {
            String common = byCountry ? COMMON_IN_ALL : COMMON_ANYWHERE;
            conditions.add(common.formatted(uncommon ? "NOT IN" : "IN", latelyIn(filter, params)));
            params.put("commonRank", NameFilter.COMMON_RANK);
        }

        return conditions.isEmpty() ? "" : " WHERE " + String.join("\n AND ", conditions);
    }

    /** Each country with its own first year: one (country, year) index range per country. */
    private static String latelyIn(NameFilter filter, Map<String, Object> params) {
        List<String> windows = new ArrayList<>();
        filter.latelySince().forEach((countryId, since) -> {
            if (filter.countryIds().isEmpty() || filter.countryIds().contains(countryId)) {
                int i = windows.size();
                windows.add("ns.country.id = :lately%dCountry AND ns.year >= :lately%dSince".formatted(i, i));
                params.put("lately" + i + "Country", countryId);
                params.put("lately" + i + "Since", since);
            }
        });
        return windows.isEmpty() ? "1 = 0" : String.join(" OR ", windows);
    }
}
