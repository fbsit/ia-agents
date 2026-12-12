package com.clasificacion.platformapi.tenancy.domain;

public record OrgMember(String userId, String email, String role, long createdAt) {
}
