package com.baibyname.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;
import jakarta.persistence.UniqueConstraint;

import java.time.OffsetDateTime;

/**
 * Origin and meaning text for one Given Name in one language.
 * At most one row per name and language (enforced by a unique constraint).
 * Absent is fine: most names have no description.
 */
@Entity
@Table(name = "name_description",
        uniqueConstraints = @UniqueConstraint(columnNames = {"given_name_id", "language"}))
public class NameDescription {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @ManyToOne
    @JoinColumn(name = "given_name_id", nullable = false)
    private GivenName givenName;

    /** ISO language code, e.g. "en" or "sv". English only to start. */
    @Column(name = "language", nullable = false, length = 10)
    private String language;

    /** The origin and meaning prose. Data, not a message key; always rendered escaped. */
    @Column(name = "text", nullable = false, columnDefinition = "TEXT")
    private String text;

    /** Where the text came from. */
    @Column(name = "source_url", nullable = false, length = 2048)
    private String sourceUrl;

    /** Licence under which the text may be shown. */
    @Column(name = "source_licence", nullable = false)
    private String sourceLicence;

    /** When a human last reviewed the text. Only reviewed text is stored. */
    @Column(name = "reviewed_at", nullable = false)
    private OffsetDateTime reviewedAt;

    public Long getId() {
        return id;
    }

    public void setId(Long id) {
        this.id = id;
    }

    public GivenName getGivenName() {
        return givenName;
    }

    public void setGivenName(GivenName givenName) {
        this.givenName = givenName;
    }

    public String getLanguage() {
        return language;
    }

    public void setLanguage(String language) {
        this.language = language;
    }

    public String getText() {
        return text;
    }

    public void setText(String text) {
        this.text = text;
    }

    public String getSourceUrl() {
        return sourceUrl;
    }

    public void setSourceUrl(String sourceUrl) {
        this.sourceUrl = sourceUrl;
    }

    public String getSourceLicence() {
        return sourceLicence;
    }

    public void setSourceLicence(String sourceLicence) {
        this.sourceLicence = sourceLicence;
    }

    public OffsetDateTime getReviewedAt() {
        return reviewedAt;
    }

    public void setReviewedAt(OffsetDateTime reviewedAt) {
        this.reviewedAt = reviewedAt;
    }
}
