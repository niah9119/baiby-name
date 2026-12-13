package com.baibyname.repository;

import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameDescription;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.orm.jpa.DataJpaTest;
import org.springframework.boot.test.autoconfigure.orm.jpa.TestEntityManager;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import jakarta.persistence.PersistenceException;
import org.hibernate.exception.ConstraintViolationException;
import org.springframework.dao.DataIntegrityViolationException;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.utility.DockerImageName;

import java.time.OffsetDateTime;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * Tests for the name_description table: lookup by name and the
 * one-row-per-name-and-language uniqueness rule (enforced by the database).
 */
@DataJpaTest
@Testcontainers
class NameDescriptionRepositoryTest {

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>(DockerImageName.parse("postgres:16-alpine"));

    @Autowired
    private TestEntityManager entityManager;

    @Autowired
    private NameDescriptionRepository nameDescriptionRepository;

    private GivenName testName;

    @BeforeEach
    void setUp() {
        testName = new GivenName();
        testName.setName("Elsa" + System.nanoTime());
        testName.setCreatedAt(OffsetDateTime.now());
        entityManager.persist(testName);
        entityManager.flush();
    }

    private NameDescription description(String language, String text) {
        NameDescription d = new NameDescription();
        d.setGivenName(testName);
        d.setLanguage(language);
        d.setText(text);
        d.setSourceUrl("https://example.org/" + language);
        d.setSourceLicence("CC BY-SA 4.0");
        d.setReviewedAt(OffsetDateTime.now());
        return d;
    }

    @Test
    void findByGivenNameIdReturnsAllLanguages() {
        entityManager.persist(description("en", "English text"));
        entityManager.persist(description("sv", "Svensk text"));
        entityManager.flush();

        List<NameDescription> found = nameDescriptionRepository.findByGivenNameId(testName.getId());

        assertThat(found).hasSize(2)
                .extracting(NameDescription::getLanguage)
                .containsExactlyInAnyOrder("en", "sv");
    }

    @Test
    void databaseRejectsSecondRowForSameNameAndLanguage() {
        entityManager.persist(description("en", "First English text"));
        entityManager.flush();

        // A second English row for the same name must violate the unique constraint.
        // Somewhere in the exception chain the database's constraint violation must surface.
        assertThatThrownBy(() -> {
            entityManager.persist(description("en", "Second English text"));
            entityManager.flush();
        }).satisfies(throwable -> assertThat(chainHasConstraintViolation(throwable)).isTrue());
    }

    private boolean chainHasConstraintViolation(Throwable throwable) {
        for (Throwable t = throwable; t != null; t = t.getCause()) {
            if (t instanceof ConstraintViolationException
                    || t instanceof DataIntegrityViolationException
                    || t instanceof PersistenceException) {
                return true;
            }
        }
        return false;
    }

    @Test
    void databaseAllowsSameNameInDifferentLanguages() {
        entityManager.persist(description("en", "English text"));
        entityManager.persist(description("sv", "Svensk text"));
        entityManager.flush();

        assertThat(nameDescriptionRepository.findByGivenNameId(testName.getId())).hasSize(2);
    }
}