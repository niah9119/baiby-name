package com.baibyname.repository;

import com.baibyname.domain.NameDescription;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

import java.util.List;

/**
 * Read-only in production: description text enters the database only through
 * the offline, human-reviewable import step (ADR 0001).
 */
@Repository
public interface NameDescriptionRepository extends JpaRepository<NameDescription, Long> {

    /**
     * All description rows for a name, in whatever languages exist.
     * The name page picks the visitor's language or falls back to English.
     */
    List<NameDescription> findByGivenNameId(Long givenNameId);
}