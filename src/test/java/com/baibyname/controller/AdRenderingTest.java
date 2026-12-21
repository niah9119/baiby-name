package com.baibyname.controller;

import com.baibyname.domain.Account;
import com.baibyname.config.AdConfig;
import com.baibyname.domain.Account;
import com.baibyname.domain.Country;
import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameStat;
import com.baibyname.repository.CountryRepository;
import com.baibyname.repository.GivenNameRepository;
import com.baibyname.repository.NameStatRepository;
import com.baibyname.service.FilterStateService;
import com.baibyname.service.RankerService;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.security.test.context.support.WithUserDetails;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.utility.DockerImageName;

import java.time.OffsetDateTime;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

/**
 * Integration tests for ad rendering with consent.
 * Verifies that:
 * - Ads are shown to consenting logged-in users
 * - Ads are not shown to declined users
 * - Ads are not shown to anonymous users without consent cookie
 * - A slot with no ID configured renders nothing at all (no "slot not configured" text)
 */
@SpringBootTest
@AutoConfigureMockMvc
@Testcontainers

class AdRenderingTest {

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>(DockerImageName.parse("postgres:16-alpine"));

    @Autowired
    private CountryRepository countryRepository;

    @Autowired
    private AdConfig adConfig;

    @Autowired
    private javax.sql.DataSource dataSource;

    @Autowired
    private GivenNameRepository givenNameRepository;

    @Autowired
    private NameStatRepository nameStatRepository;

    @Autowired
    private FilterStateService filterStateService;

    @Autowired
    private MockMvc mockMvc;

    private Country sweden;

    /**
     * Ads on with a publisher, but no slot IDs: the "slot not configured" state
     * {@link #unconfiguredSlotRendersNothingVisible} exercises. The slot IDs live on a single
     * shared {@link AdConfig} bean, so they cannot come from a @DynamicPropertySource (that
     * would also configure them for every other test); {@link #withSlotIds(Runnable)} sets
     * and restores them on the bean for one test.
     */
    @DynamicPropertySource
    static void configureTestContainers(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", postgres::getJdbcUrl);
        registry.add("spring.datasource.username", postgres::getUsername);
        registry.add("spring.datasource.password", postgres::getPassword);
        registry.add("baibyname.ad.enabled", () -> "true");
        registry.add("baibyname.ad.publisher-id", () -> "ca-pub-1234567890123456");
    }


    @BeforeEach
    void setUp() {
        sweden = countryRepository.findByCode("SE").orElseThrow();
        ensureAdVisitor();
    }

    /**
     * Inserts the ad visitor through JDBC. The repository insert runs in a transaction that
     * rolls back with the test, but @WithUserDetails resolves the account before the test
     * starts, so it has to be committed.
     */
    private void ensureAdVisitor() {
        try (Connection conn = dataSource.getConnection();
             PreparedStatement check = conn.prepareStatement(
                     "SELECT 1 FROM account WHERE email = ?");
             PreparedStatement insert = conn.prepareStatement(
                     "INSERT INTO account (email, password_hash, created_at) VALUES (?, ?, ?)")) {
            check.setString(1, AD_VISITOR_EMAIL);
            if (check.executeQuery().next()) {
                return;
            }
            insert.setString(1, AD_VISITOR_EMAIL);
            insert.setString(2, "{noop}irrelevant");
            insert.setObject(3, OffsetDateTime.now());
            insert.executeUpdate();
        } catch (SQLException e) {
            throw new IllegalStateException("Could not ensure the ad visitor account", e);
        }
    }

    /**
     * A resolved account for the tests that need one: AdService reads the consent cookie only
     * for anonymous visitors. Created once and committed, left in place, because
     * @WithUserDetails resolves it before each test method.
     */
    static final String AD_VISITOR_EMAIL = "ads-anon@example.com";

    private void withSlotIds(ThrowingRunnable body) {
        AdConfig.SlotConfig below = adConfig.getBelowFilterPanel();
        AdConfig.SlotConfig between = adConfig.getBetweenBrowsePages();
        AdConfig.SlotConfig onName = adConfig.getOnNameLandingPage();
        below.setId("1234567890");
        between.setId("2345678901");
        onName.setId("3456789012");
        try {
            body.run();
        } catch (Exception e) {
            throw new IllegalStateException(e);
        } finally {
            below.setId("");
            between.setId("");
            onName.setId("");
        }
    }

    // --- Tests for anonymous users ---

    @Test
    void anonymousUserWithoutConsent_doesNotSeeAdMarkup() throws Exception {
        // Setup: Create a name with stats so candidate list renders
        GivenName testName = new GivenName();
        testName.setName("AdTestName" + System.nanoTime());
        testName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(testName);

        NameStat stat = new NameStat();
        stat.setGivenName(testName);
        stat.setCountry(sweden);
        stat.setSex("Boy");
        stat.setYear(2023);
        stat.setCount(100);
        stat.setRank(50);
        stat.setCreatedAt(OffsetDateTime.now());
        nameStatRepository.save(stat);

        // Clear authentication for anonymous access
        org.springframework.security.core.context.SecurityContextHolder.clearContext();

        // Act: Get the browse page
        String responseHtml = mockMvc.perform(get("/browse"))
                .andExpect(status().isOk())
                .andReturn()
                .getResponse()
                .getContentAsString();

        // Assert: Should NOT contain adsbygoogle
        assertThat(responseHtml).doesNotContain("adsbygoogle");
        assertThat(responseHtml).doesNotContain("push({})");
    }

    @Test
    void consentCookieWithConfiguredSlots_seesAdMarkup() throws Exception {
        // A consented visitor (resolved via the account, no consent row) with slot IDs
        // configured on the bean: the ad markup renders.
        String consentJson = "{\"cookies\":true,\"processing\":true,\"marketing\":true}";
        withSlotIds(() -> {
            String responseHtml = perform("/browse", consentJson);
            assertThat(responseHtml).contains("adsbygoogle").contains("data-ad-slot");
        });
    }

    @Test
    void anonymousUserDeclinedConsent_doesNotSeeAdMarkup() throws Exception {
        // Setup: Create a name with stats
        GivenName testName = new GivenName();
        testName.setName("AdTestName3" + System.nanoTime());
        testName.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(testName);

        NameStat stat = new NameStat();
        stat.setGivenName(testName);
        stat.setCountry(sweden);
        stat.setSex("Boy");
        stat.setYear(2023);
        stat.setCount(100);
        stat.setRank(50);
        stat.setCreatedAt(OffsetDateTime.now());
        nameStatRepository.save(stat);

        // Act: Get the browse page with declined consent cookie
        String consentJson = "{\"cookies\":false,\"processing\":false,\"marketing\":false}";
        String responseHtml = mockMvc.perform(get("/browse")
                        .cookie(new jakarta.servlet.http.Cookie("baibyname_consent", consentJson)))
                .andExpect(status().isOk())
                .andReturn()
                .getResponse()
                .getContentAsString();

        // Assert: Should NOT contain adsbygoogle
        assertThat(responseHtml).doesNotContain("adsbygoogle");
        assertThat(responseHtml).doesNotContain("push({})");
    }

    @Test
    @WithUserDetails(value = AdRenderingTest.AD_VISITOR_EMAIL)
    void configuredSlotWithoutConsentBoxRendersNothing() throws Exception {
        // Act/Assert: name page for a slot that IS configured, as a resolved visitor with a
        // consent cookie. AdService reads the cookie only for anonymous visitors and the
        // database consent row for everyone else; with neither, no ad may render -- and no
        // "Consent required for ads" box either (that branch is now unreachable).
        withSlotIds(() -> assertThat(bodyOf(performNamePage()))
                .doesNotContain("Consent required for ads")
                .doesNotContain("ad-slot-empty")
                .doesNotContain("ad-label"));
    }

    @Test
    @WithUserDetails(value = AdRenderingTest.AD_VISITOR_EMAIL)
    void unconfiguredSlotRendersNothingVisible() throws Exception {
        // Setup: ads enabled, but no slot ID configured for on-name-landing-page (setUp default)
        // Act/Assert: the name page renders no placeholder text, no empty slot box and no ad
        // markup. Checked against the body, because the layout's <style> block names the
        // CSS classes.
        assertThat(bodyOf(performNamePage()))
                .doesNotContain("Ad slot not configured")
                .doesNotContain("ad-slot-empty")
                .doesNotContain("data-ad-slot");
    }

    /** Performs a GET with the given consent cookie. */
    private String perform(String url, String consentJson) {
        try {
            return mockMvc.perform(get(url)
                            .cookie(new jakarta.servlet.http.Cookie("baibyname_consent", consentJson)))
                    .andExpect(status().isOk())
                    .andReturn()
                    .getResponse()
                    .getContentAsString();
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    /** A test body that may fail. */
    @FunctionalInterface
    private interface ThrowingRunnable {
        void run() throws Exception;
    }

    /** Renders a name landing page as a resolved visitor with a full consent cookie. */
    private String performNamePage() throws Exception {
        GivenName name = new GivenName();
        name.setName("AdSlotPage" + System.nanoTime());
        name.setCreatedAt(OffsetDateTime.now());
        givenNameRepository.save(name);
        NameStat stat = new NameStat();
        stat.setGivenName(name);
        stat.setCountry(sweden);
        stat.setSex("Boy");
        stat.setYear(2023);
        stat.setCount(100);
        stat.setRank(50);
        stat.setCreatedAt(OffsetDateTime.now());
        nameStatRepository.save(stat);

        String consentJson = "{\"cookies\":true,\"processing\":true,\"marketing\":true}";
        try {
            return mockMvc.perform(get("/names/" + name.getName())
                            .cookie(new jakarta.servlet.http.Cookie("baibyname_consent", consentJson)))
                    .andExpect(status().isOk())
                    .andReturn()
                    .getResponse()
                    .getContentAsString();
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    /** Everything after the layout's <style> block, i.e. the markup visitors actually see. */
    private static String bodyOf(String html) {
        return html.substring(html.indexOf("</style>"));
    }
}

