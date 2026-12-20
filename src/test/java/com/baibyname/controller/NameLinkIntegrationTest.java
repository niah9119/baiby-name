package com.baibyname.controller;

import com.baibyname.domain.Account;
import com.baibyname.domain.Country;
import com.baibyname.domain.GivenName;
import com.baibyname.domain.NameStat;
import com.baibyname.domain.Shortlist;
import com.baibyname.domain.ShortlistEntry;
import com.baibyname.domain.ShortlistMember;
import com.baibyname.domain.ShareLink;
import com.baibyname.repository.AccountRepository;
import com.baibyname.repository.CountryRepository;
import com.baibyname.repository.GivenNameRepository;
import com.baibyname.repository.NameStatRepository;
import com.baibyname.repository.ShareLinkRepository;
import com.baibyname.repository.ShortlistEntryRepository;
import com.baibyname.repository.ShortlistMemberRepository;
import com.baibyname.repository.ShortlistRepository;
import com.baibyname.llm.LlmGateway;
import com.baibyname.service.FilterStateService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.test.context.support.WithMockUser;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.utility.DockerImageName;

import java.net.URI;
import java.time.OffsetDateTime;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Integration tests for #157: every list of names links each name to
 * /names/{name} so the detail pages are reachable in-app, and following
 * the rendered link returns 200 (a link to a 404 is worse than no link).
 */
@SpringBootTest
@AutoConfigureMockMvc
@Testcontainers
class NameLinkIntegrationTest {

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>(DockerImageName.parse("postgres:16-alpine"));

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private GivenNameRepository givenNameRepository;

    @Autowired
    private NameStatRepository nameStatRepository;

    @Autowired
    private CountryRepository countryRepository;

    @Autowired
    private ShortlistRepository shortlistRepository;

    @Autowired
    private ShortlistMemberRepository shortlistMemberRepository;

    @Autowired
    private ShortlistEntryRepository shortlistEntryRepository;

    @Autowired
    private AccountRepository accountRepository;

    @Autowired
    private ShareLinkRepository shareLinkRepository;

    @Autowired
    private FilterStateService filterStateService;

    @Autowired
    private LlmGateway llmGateway;

    private Country sweden;
    private MockHttpSession interviewSession;

    @DynamicPropertySource
    static void configureTestContainers(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", postgres::getJdbcUrl);
        registry.add("spring.datasource.username", postgres::getUsername);
        registry.add("spring.datasource.password", postgres::getPassword);
    }

    @BeforeEach
    void setUp() {
        sweden = countryRepository.findByCode("SE").orElseThrow();
        filterStateService.reset();
    }

    // --- helpers ---

    private GivenName createName(String name) {
        GivenName givenName = new GivenName();
        givenName.setName(name);
        givenName.setCreatedAt(OffsetDateTime.now());
        givenName = givenNameRepository.save(givenName);

        NameStat stat = new NameStat();
        stat.setGivenName(givenName);
        stat.setCountry(sweden);
        stat.setSex("Girl");
        stat.setYear(2023);
        stat.setCount(100);
        stat.setRank(50);
        stat.setCreatedAt(OffsetDateTime.now());
        nameStatRepository.save(stat);

        return givenName;
    }

    /** A name with a NameStat of the given sex in Sweden (2023). */
    private GivenName createNameWithSex(String name, String sex) {
        GivenName givenName = new GivenName();
        givenName.setName(name);
        givenName.setCreatedAt(OffsetDateTime.now());
        givenName = givenNameRepository.save(givenName);
        NameStat stat = new NameStat();
        stat.setGivenName(givenName);
        stat.setCountry(sweden);
        stat.setSex(sex);
        stat.setYear(2023);
        stat.setCount(100);
        stat.setRank(50);
        stat.setCreatedAt(OffsetDateTime.now());
        nameStatRepository.save(stat);
        return givenName;
    }

    /**
     * Render the interview page in a session filtered to the given sex and
     * country, via the /browse filter endpoints (the same shared filter state).
     * Returns the interview HTML and remembers the session for parity checks.
     */
    private String interviewHtmlFilteredTo(String sex, String countryCode) throws Exception {
        MockHttpSession session = new MockHttpSession();
        mockMvc.perform(get("/browse").session(session))
                .andExpect(status().isOk());
        if (sex != null) {
            mockMvc.perform(post("/browse/filter/sex/" + sex)
                            .with(csrf())
                            .session(session))
                    .andExpect(status().isOk());
        }
        if (countryCode != null) {
            mockMvc.perform(post("/browse/filter/country/" + countryCode)
                            .with(csrf())
                            .session(session))
                    .andExpect(status().isOk());
        }
        this.interviewSession = session;
        return mockMvc.perform(get("/interview").session(session))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
    }

    /** Account + shortlist + member + one entry for the given name. */
    private void createEntryForAccount(String email, GivenName name) {
        Account account = new Account();
        account.setEmail(email);
        account.setPasswordHash("$2a$10$dummyhash");
        account.setCreatedAt(OffsetDateTime.now());
        account = accountRepository.save(account);

        Shortlist shortlist = new Shortlist();
        shortlist.setName("Shortlist for " + email);
        shortlist.setCreatedAt(OffsetDateTime.now());
        shortlist = shortlistRepository.save(shortlist);

        ShortlistMember member = new ShortlistMember();
        member.setShortlist(shortlist);
        member.setAccount(account);
        member.setCreatedAt(OffsetDateTime.now());
        member = shortlistMemberRepository.save(member);

        ShortlistEntry entry = new ShortlistEntry();
        entry.setShortlist(shortlist);
        entry.setGivenName(name);
        entry.setMember(member);
        entry.setAddedAt(OffsetDateTime.now());
        shortlistEntryRepository.saveAndFlush(entry);
    }

    /**
     * Render the browse page filtered to Sweden in a fresh session.
     * Filter state is session-scoped, so the session must be shared across
     * the filter POST and the page render that reads it back.
     */
    private String browseFilteredToSweden() throws Exception {
        MockHttpSession session = new MockHttpSession();
        // Prime the session so the CSRF token is present for the filter POST.
        mockMvc.perform(get("/browse").session(session))
                .andExpect(status().isOk());
        // The filter POST returns the rendered candidate-list fragment itself
        // (browse :: browse-content), which is what the browser swaps in.
        return mockMvc.perform(post("/browse/filter/country/SE")
                        .with(csrf())
                        .session(session))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
    }

    private String csrfToken(String html) {
        Matcher m = Pattern.compile(
                "<meta[^>]+name=[\"']_csrf[\"'][^>]+content=[\"']([^\"']+)[\"']").matcher(html);
        assertThat(m.find()).as("CSRF meta tag present in page").isTrue();
        return m.group(1);
    }

    /**
     * Extract the href of the link whose anchor text is exactly the given name.
     * Only the template's relative path is kept, so the URL encoding the
     * browser would perform on a real click is exercised by the follow below.
     */
    private String extractNameLinkHref(String html, String name) {
        Matcher m = Pattern.compile(
                "<a[^>]+href=\"(/names/[^\"]+)\"[^>]*>" + Pattern.quote(name) + "</a>")
                .matcher(html);
        assertThat(m.find()).as("link to /names/ with anchor text '%s' present", name).isTrue();
        return m.group(1);
    }

    /** The anchor texts of all /names/ links, in page order. */
    private java.util.List<String> linkedNames(String html) {
        return Pattern.compile("<a[^>]+href=\"/names/[^\"]+\"[^>]*>([^<]+)</a>").matcher(html)
                .results().map(m -> m.group(1)).toList();
    }

    /** Follow the extracted href and assert it resolves with 200 (not a 404). */
    private void assertLinkResolves(String href) throws Exception {
        // Perform as the browser would: the href string with its percent-encoding intact.
        MockHttpServletResponse response = mockMvc.perform(get(URI.create(href)))
                .andReturn().getResponse();
        assertThat(response.getStatus())
                .as("link %s resolves with 200", href)
                .isEqualTo(200);
    }

    // --- browse page ---

    @Test
    void browseCardLinksToNamePageAndLinkResolves() throws Exception {
        GivenName name = createName("Länkad" + System.nanoTime());

        String html = browseFilteredToSweden();

        String href = extractNameLinkHref(html, name.getName());
        assertLinkResolves(href);
    }

    @Test
    void browseCardLinkWorksForNameWithApostropheAndFollowsTo200() throws Exception {
        // Apostrophes are present in the corpus (e.g. A'Isha). Thymeleaf renders
        // the apostrophe in both the anchor text and the href as the HTML entity
        // &#39;; a browser resolves entities in an href before sending the
        // request, so the click reaches /names/A'Isha and must return 200
        // (#157 acceptance criterion: a link to a 404 is worse than no link).
        GivenName name = createName("A'Isha" + System.nanoTime());

        String html = browseFilteredToSweden();
        String href = extractNameLinkHref(html, name.getName().replace("'", "&#39;"));
        assertThat(href).contains("A&#39;Isha");
        mockMvc.perform(get(URI.create("/names/" + name.getName())))
                .andExpect(status().isOk());
    }

    @Test
    void browseCardLinkWorksForNonAsciiNameAndFollowsTo200() throws Exception {
        GivenName name = createName("Söder" + System.nanoTime());

        String html = browseFilteredToSweden();

        String href = extractNameLinkHref(html, name.getName());
        assertLinkResolves(href);
    }

    @Test
    void browseCardHasLinkAndSeparateHeartButton() throws Exception {
        // The card must have a link to the name page AND a separate shortlist toggle,
        // so clicking one does not trigger the other.
        GivenName name = createName("Björk" + System.nanoTime());

        // No country filter: browse lists every name in the universe.
        String html = mockMvc.perform(get("/browse"))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();

        // 1. The name is a link to its detail page.
        extractNameLinkHref(html, name.getName());

        // 2. The link element carries no htmx attributes of its own...
        Matcher link = Pattern.compile(
                "<a(?<before>[^>]*)href=\"[^\"]*\"(?<after>[^>]*)>"
                        + Pattern.quote(name.getName()) + "</a>").matcher(html);
        assertThat(link.find()).isTrue();
        assertThat(link.group("before") + link.group("after"))
                .doesNotContain("hx-post").doesNotContain("hx-get");

        // 3. ...and the shortlist toggle is a separate <button> with its own hx-post.
        Matcher heart = Pattern.compile(
                "<button(?<attrs>[^>]*)hx-post=\"/shortlist/(add|remove)/" + name.getId() + "\"")
                .matcher(html);
        assertThat(heart.find()).as("separate heart toggle button for the name").isTrue();
    }

    @Test
    void namePageResolvesApostropheInBothEncodedAndRawForm() throws Exception {
        // A name typed or linked with a raw apostrophe must resolve; so must
        // the percent-encoded form (#157).
        GivenName name = createName("O'Isha" + System.nanoTime());

        mockMvc.perform(get("/names/" + name.getName()))
                .andExpect(status().isOk());
        mockMvc.perform(get(URI.create("/names/" + name.getName().replace("'", "%27"))))
                .andExpect(status().isOk());
    }

    // --- shortlist page (anonymous session) ---

    @Test
    void shortlistEntryLinksToNamePageAndLinkResolves() throws Exception {
        GivenName name = createName("Shortlistad" + System.nanoTime());

        MockHttpSession session = new MockHttpSession();
        String browseHtml = mockMvc.perform(get("/browse").session(session))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        mockMvc.perform(post("/shortlist/add/" + name.getId())
                        .header("X-CSRF-TOKEN", csrfToken(browseHtml))
                        .session(session))
                .andExpect(status().isOk());

        String html = mockMvc.perform(get("/shortlist").session(session))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();

        String href = extractNameLinkHref(html, name.getName());
        assertLinkResolves(href);
    }

    // --- shared shortlist page (/s/{token}) ---

    @Test
    void sharedShortlistEntryLinksToNamePageAndLinkResolves() throws Exception {
        GivenName name = createName("Delad" + System.nanoTime());
        String email = "links-" + System.nanoTime() + "@example.com";
        createEntryForAccount(email, name);

        Shortlist shortlist = shortlistRepository.findAll().stream()
                .filter(sl -> sl.getName().equals("Shortlist for " + email))
                .findFirst().orElseThrow();

        String shareToken = "share-token-" + System.nanoTime();
        ShareLink shareLink = new ShareLink();
        shareLink.setShortlist(shortlist);
        shareLink.setEmail(email);
        shareLink.setDisplayName("Link Tester");
        shareLink.setShareToken(shareToken);
        shareLink.setOwnerToken("owner-token-" + System.nanoTime());
        shareLink.setAccessLevel(ShareLink.AccessLevel.READ_ONLY);
        shareLink.setCreatedAt(OffsetDateTime.now());
        shareLinkRepository.save(shareLink);

        String html = mockMvc.perform(get("/s/" + shareToken))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();

        String href = extractNameLinkHref(html, name.getName());
        assertLinkResolves(href);
    }

    // --- advice page (shortlist selection list) ---

    @Test
    @WithMockUser(username = "advice-links@example.com")
    void adviceShortlistEntryLinksToNamePageAndLinkResolves() throws Exception {
        GivenName name = createName("Rådgivning" + System.nanoTime());
        createEntryForAccount("advice-links@example.com", name);

        MockHttpServletResponse response = mockMvc.perform(get("/advice"))
                .andExpect(status().isOk())
                .andReturn().getResponse();

        String href = extractNameLinkHref(response.getContentAsString(), name.getName());
        assertLinkResolves(href);
    }

    // --- interview page (#163) ---

    @Test
    void interviewPageListsMatchingNamesAndLeavesOutNonMatching() throws Exception {
        // The sex filter admits names whose Sweden stat carries that sex
        // (>= 10% share). Filtered to Girl, the Girl name shows and the Boy
        // name does not.
        GivenName girl = createNameWithSex("Intjev1" + System.nanoTime(), "Girl");
        GivenName boy = createNameWithSex("Intjej1" + System.nanoTime(), "Boy");

        String girlHtml = interviewHtmlFilteredTo("Girl", "SE");

        assertThat(linkedNames(girlHtml)).contains(girl.getName()).doesNotContain(boy.getName());
    }

    @Test
    void interviewPageShowsTheCandidateListOnce() throws Exception {
        String html = interviewHtmlFilteredTo("Girl", "SE");

        assertThat(Pattern.compile("id=\"interview-candidates\"").matcher(html).results().count())
                .isEqualTo(1);
    }

    @Test
    void interviewPageAndBrowseAgreeForTheSameFilterState() throws Exception {
        // Same session, same filters: the interview preview and the browse
        // first page (both 10 names) list exactly the same names in the same order.
        GivenName name = createNameWithSex("Intjev2" + System.nanoTime(), "Girl");

        String interviewHtml = interviewHtmlFilteredTo("Girl", "SE");
        String browseHtml = mockMvc.perform(get("/browse").session(interviewSession))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();

        assertThat(linkedNames(interviewHtml)).contains(name.getName())
                .isEqualTo(linkedNames(browseHtml));
    }

    @Test
    void interviewToolCallsChangeTheSessionFiltersOnceAndRefreshTheList() throws Exception {
        // The page posts the LLM's tool calls back; they must change this
        // session's Filters - the same ones /browse reads - and the returned
        // fragment must list the newly matching names.
        GivenName girl = createNameWithSex("IntTool" + System.nanoTime(), "Girl");
        GivenName boy = createNameWithSex("IntToolb" + System.nanoTime(), "Boy");
        MockHttpSession session = new MockHttpSession();
        mockMvc.perform(get("/interview").session(session)).andExpect(status().isOk());

        String calls = "[{\"name\":\"set_sex\",\"arguments\":\"{\\\"sex\\\":\\\"Girl\\\"}\"},"
                + "{\"name\":\"set_countries\",\"arguments\":\"{\\\"countries\\\":[\\\"SE\\\"]}\"}]";
        MockHttpServletResponse first = mockMvc.perform(post("/interview/filters")
                        .with(csrf()).session(session).param("calls", calls))
                .andExpect(status().isOk())
                .andReturn().getResponse();

        assertThat(first.getHeader("X-Filters-Changed")).isEqualTo("true");
        assertThat(linkedNames(first.getContentAsString()))
                .contains(girl.getName()).doesNotContain(boy.getName());

        String browseHtml = mockMvc.perform(get("/browse").session(session))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        assertThat(linkedNames(browseHtml)).isEqualTo(linkedNames(first.getContentAsString()));

        // Sending the same calls again changes nothing: each applies once.
        MockHttpServletResponse second = mockMvc.perform(post("/interview/filters")
                        .with(csrf()).session(session).param("calls", calls))
                .andExpect(status().isOk())
                .andReturn().getResponse();
        assertThat(second.getHeader("X-Filters-Changed")).isEqualTo("false");
        assertThat(linkedNames(second.getContentAsString()))
                .isEqualTo(linkedNames(first.getContentAsString()));
    }

    @Test
    void interviewPageRendersNamesWhenLlmUnavailable() throws Exception {
        // ADR 0002: with the LLM down, the interview page must still load and
        // list names for the current filters - only the conversation degrades.
        // Nothing listens on the test profile's LLM endpoint; check that
        // rather than assume it, so this test cannot pass with an LLM up.
        assertThat(llmGateway.isAvailable()).as("LLM unreachable in this test").isFalse();
        GivenName name = createNameWithSex("IntejLlm" + System.nanoTime(), "Girl");

        String html = interviewHtmlFilteredTo("Girl", "SE");

        assertThat(linkedNames(html)).contains(name.getName());
    }

    @Test
    void interviewPageLinksNonAsciiNameAndFollowsTo200() throws Exception {
        GivenName name = createNameWithSex("Intjejä" + System.nanoTime(), "Girl");

        String html = interviewHtmlFilteredTo(null, "SE");

        String href = extractNameLinkHref(html, name.getName());
        assertLinkResolves(href);
    }
}
