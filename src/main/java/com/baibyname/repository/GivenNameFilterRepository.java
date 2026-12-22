package com.baibyname.repository;

import com.baibyname.domain.GivenName;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;

/**
 * The browse filters as one query. Part of {@link GivenNameRepository}.
 */
public interface GivenNameFilterRepository {

    /**
     * Names matching every active filter, ordered by name. The page and its total come
     * from the same WHERE clause, so the total counts exactly the names the pages list.
     * An unpaged request returns every match.
     */
    Page<GivenName> findByFilter(NameFilter filter, Pageable pageable);
}
