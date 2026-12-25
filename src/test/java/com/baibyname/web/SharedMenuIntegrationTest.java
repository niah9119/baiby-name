package com.baibyname.web;

import com.baibyname.domain.Country;
import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameStat;
import com.baibyname.repository.CountryRepository;
import com.baibyname.repository.GivenNameRepository;
import com.baibyname.repository.NameStatRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.utility.DockerImageName;

import java.time.OffsetDateTime;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.user;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Verifies issue #172: the menu bar and footer are one shared fragment
 * ({@code layout :: navigation} / {@code layout :: footer}) rendered once on each page,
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

    private String render(MockHttpServletRequestBuilder request) throws Exception {
        return mockMvc.perform(request)
                .andExpect(status().isOk())
                .andReturn()
                .getResponse()
                .getContentAsString();
    }

    @ParameterizedTest
    @ValueSource(strings = {"/", "/browse", "/interview", "/shortlist", "/names/{name}"})
    void pageRendersTheSharedMenuAndFooterOnce(String url) throws Exception {
        String anonymous = render(get(url, url.contains("{") ? new Object[]{testName.getName()} : new Object[0]));
        assertThat(anonymous)
                .containsOnlyOnce("<nav")
                .containsOnlyOnce("id=\"language-switcher\"")
                .containsOnlyOnce("<footer")
                .containsOnlyOnce("<title")
                .doesNotContain("href=\"/account\"");

        String loggedIn = render(get(url, url.contains("{") ? new Object[]{testName.getName()} : new Object[0])
                .with(user("parent@example.com")));
        assertThat(loggedIn).containsOnlyOnce("<nav").containsOnlyOnce("href=\"/account\"");
    }

    /** #185: below 768 px the menu is behind a button, with each link still written once. */
    @Test
    void phonesGetAButtonThatOpensTheSameMenu() throws Exception {
        String html = render(get("/browse"));
        String nav = html.substring(html.indexOf("<nav"), html.indexOf("</nav>"));

        String button = nav.substring(nav.indexOf("<button"), nav.indexOf("</button>"));
        assertThat(button)
                .contains("type=\"button\"", "aria-expanded=\"false\"", "aria-controls=\"site-menu\"", "aria-label=\"Menu\"");

        String menu = nav.substring(nav.indexOf("id=\"site-menu\""));
        assertThat(menu)
                .containsOnlyOnce("href=\"/browse\"")
                .containsOnlyOnce("href=\"/interview\"")
                .containsOnlyOnce("href=\"/shortlist\"")
                .containsOnlyOnce("href=\"/login\"")
                .containsOnlyOnce("id=\"language-switcher\"");
        assertThat(render(get("/browse").param("lang", "sv"))).contains("aria-label=\"Meny\"");
    }

    /** The shared head used to replace a page's own title and styles. */
    @Test
    void pageKeepsItsOwnTitleAndStyles() throws Exception {
        assertThat(render(get("/browse"))).contains("<title>Browse Names - BaibyName</title>");
        assertThat(render(get("/interview")))
                .contains("<title>Interview - BaibyName</title>")
                .contains("#chat-input-container {")
                .containsOnlyOnce("cdn.tailwindcss.com");
    }

    @Test
    void languageSwitcherChangesTheLanguageAndRemembersIt() throws Exception {
        MvcResult switched = mockMvc.perform(get("/interview").param("lang", "sv"))
                .andExpect(status().isOk())
                .andReturn();
        assertThat(switched.getResponse().getContentAsString()).contains("Skriv ditt meddelande...");

        assertThat(render(get("/browse").cookie(switched.getResponse().getCookie("baibyname_locale"))))
                .contains("<title>Bläddra namn - BaibyName</title>");
        assertThat(render(get("/browse").param("lang", "not a language"))).contains("Browse Names");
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
}
