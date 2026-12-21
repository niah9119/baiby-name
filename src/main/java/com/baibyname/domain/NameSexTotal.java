package com.baibyname.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Embeddable;
import jakarta.persistence.EmbeddedId;
import jakarta.persistence.Entity;
import jakarta.persistence.Table;
import org.hibernate.annotations.Immutable;
import org.hibernate.annotations.Synchronize;

import java.io.Serializable;

/**
 * Recorded births of a Given Name for one sex in one country, summed over all years.
 *
 * <p>Derived from {@code name_stat} by database triggers (migration V11) and read only
 * by the sex filter. {@link Synchronize} names {@code name_stat} so that Hibernate
 * flushes pending {@link NameStat} changes before a query reads these totals.
 */
@Entity
@Immutable
@Table(name = "name_sex_total")
@Synchronize("name_stat")
public class NameSexTotal {

    @EmbeddedId
    private Key id;

    @Column(name = "total", nullable = false)
    private Long total;

    protected NameSexTotal() {
    }

    public Key getId() {
        return id;
    }

    public Long getTotal() {
        return total;
    }

    @Embeddable
    public record Key(
            @Column(name = "given_name_id") Long givenNameId,
            @Column(name = "country_id") Long countryId,
            @Column(name = "sex") String sex) implements Serializable {
    }
}
