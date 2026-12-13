package com.baibyname.repository;

import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameDescription;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.orm.jpa.DataJpaTest;
import org.springframework.boot.test.autoconfigure.orm.jpa.TestEntityManager;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.jdbc.core.JdbcTemplate;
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

    @Autowired
    private JdbcTemplate jdbcTemplate;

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

    // The rejection tests insert with SQL, so it is the database that refuses and not the
    // entity mapping: the import pipeline writes to this table without going through JPA.
    // One rejected insert per test, because PostgreSQL fails every later statement too.

    private static final String URL = "https://example.org/elsa";
    private static final String LICENCE = "CC BY-SA 4.0";

    private void insert(String url, String licence, OffsetDateTime reviewedAt) {
        jdbcTemplate.update("""
                INSERT INTO name_description (given_name_id, language, text, source_url, source_licence, reviewed_at)
                VALUES (?, 'en', 'English text', ?, ?, ?)
                """, testName.getId(), url, licence, reviewedAt);
    }

    @Test
    void databaseRejectsSecondRowForSameNameAndLanguage() {
        insert(URL, LICENCE, OffsetDateTime.now());

        assertThatThrownBy(() -> insert(URL, LICENCE, OffsetDateTime.now()))
                .hasMessageContaining("uq_name_description_name_language");
    }

    @Test
    void databaseRejectsTextWithoutASource() {
        assertThatThrownBy(() -> insert(null, LICENCE, OffsetDateTime.now()))
                .hasMessageContaining("null value in column \"source_url\"");
    }

    @Test
    void databaseRejectsTextWithoutALicence() {
        assertThatThrownBy(() -> insert(URL, null, OffsetDateTime.now()))
                .hasMessageContaining("null value in column \"source_licence\"");
    }

    @Test
    void databaseRejectsTextNobodyHasReviewed() {
        assertThatThrownBy(() -> insert(URL, LICENCE, null))
                .hasMessageContaining("null value in column \"reviewed_at\"");
    }

    @Test
    void databaseRejectsASourceThatIsNotAWebAddress() {
        assertThatThrownBy(() -> insert("javascript:alert(1)", LICENCE, OffsetDateTime.now()))
                .hasMessageContaining("name_description_source_url_check");
    }

    @Test
    void deletingANameDeletesItsDescriptions() {
        entityManager.persist(description("en", "English text"));
        entityManager.flush();

        entityManager.getEntityManager()
                .createNativeQuery("DELETE FROM given_name WHERE id = :id")
                .setParameter("id", testName.getId())
                .executeUpdate();
        entityManager.clear();

        assertThat(nameDescriptionRepository.findByGivenNameId(testName.getId())).isEmpty();
    }

    @Test
    void databaseAllowsSameNameInDifferentLanguages() {
        entityManager.persist(description("en", "English text"));
        entityManager.persist(description("sv", "Svensk text"));
        entityManager.flush();

        assertThat(nameDescriptionRepository.findByGivenNameId(testName.getId())).hasSize(2);
    }
}