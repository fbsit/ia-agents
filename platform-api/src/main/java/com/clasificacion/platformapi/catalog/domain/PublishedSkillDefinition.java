package com.clasificacion.platformapi.catalog.domain;

/** Ultima version publicada de una skill (snapshot de skill_versions). */
public record PublishedSkillDefinition(
    String skillId,
    String name,
    int version,
    String definitionJson
) {
}
