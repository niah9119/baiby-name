package com.baibyname.web;

import com.baibyname.domain.Country;
import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameStat;
import com.baibyname.repository.CountryRepository;
import com.baibyname.repository.GivenNameRepository;
import com.baibyname.repository.NameStatRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.security.test.context.support.WithMockUser;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.utility.DockerImageName;

import java.time.OffsetDateTime;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Verifies issue #172: the menu bar and footer are one shared fragment
 * ({@code layout :: navigation} / {@code layout :: footer}) rendered on every public page,
 * and that the menu sits outside the {@code #browse-content} fragment swapped by HTMX.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@Testcontainers
class SharedMenuIntegrationTest {

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>(DockerImageName.parse("postgres:16-alpine"));

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private GivenNameRepository givenNameRepository;

    @Autowired
    private CountryRepository countryRepository;

    @Autowired
    private NameStatRepository nameStatRepository;

    private Country sweden;
    private GivenName testName;

    @DynamicPropertySource
    static void configureTestContainers(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", postgres::getJdbcUrl);
        registry.add("spring.datasource.username", postgres::getUsername);
        registry.add("spring.datasource.password", postgres::getPassword);
    }

    @BeforeEach
    void setUp() {
        sweden = countryRepository.findByCode("SE").orElseThrow();
        testName = new GivenName();
        testName.setName("SharedMenu" + System.nanoTime());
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
    }

    private String render(String url) throws Exception {
        return mockMvc.perform(get(url))
                .andExpect(status().isOk())
                .andReturn()
                .getResponse()
                .getContentAsString();
    }

    @Test
    void everyPageRendersTheSharedMenuAndFooterExactlyOnce() throws Exception {
        for (String url : new String[]{"/", "/browse", "/interview"}) {
            String html = render(url);
            assertThat(html)
                    .as("footer rendered once on " + url)
                    .contains("/privacy-policy")
                    .contains("/gdpr/consent");
            assertThat(countOccurrences(html, "<nav"))
                    .as("exactly one <nav> on " + url)
                    .isEqualTo(1);
        }
    }

    @Test
    @WithMockUser
    void shortlistPageRendersTheSharedMenuOnce() throws Exception {
        String html = render("/shortlist");
        assertThat(countMenuLinks(html)).isEqualTo(1);
        assertThat(countOccurrences(html, "<nav")).isEqualTo(1);
    }

    @Test
    void namePageRendersTheSharedMenuAndFooterOnce() throws Exception {
        String html = render("/names/" + testName.getName());
        assertThat(countMenuLinks(html)).isEqualTo(1);
        assertThat(countOccurrences(html, "<nav")).isEqualTo(1);
        assertThat(html).contains("/privacy-policy");
    }

    @Test
    void browseFilterClickReturnsOnlyTheBrowseContentFragmentWithoutAMenu() throws Exception {
        MockHttpSession session = new MockHttpSession();

        mockMvc.perform(post("/browse/filter/sex/Boy").with(csrf()).session(session))
                .andExpect(status().isOk());

        String html = mockMvc.perform(post("/browse/filter/sex/Girl")
                        .header("HX-Request", "true")
                        .with(csrf()).session(session))
                .andExpect(status().isOk())
                .andReturn()
                .getResponse()
                .getContentAsString();

        assertThat(html)
                .contains("id=\"browse-content\"")
                .doesNotContain("<nav")
                .doesNotContain("id=\"language-switcher\"")
                .doesNotContain("<footer");
    }

    /** Counts the shared menu's link to /interview, which only the menu fragment carries. */
    private static int countMenuLinks(String html) {
        return countOccurrences(html, "/interview\"");
    }

    private static int countOccurrences(String html, String needle) {
        int count = 0;
        int i = 0;
        while ((i = html.indexOf(needle, i)) >= 0) {
            count++;
            i += needle.length();
        }
        return count;
    }

}