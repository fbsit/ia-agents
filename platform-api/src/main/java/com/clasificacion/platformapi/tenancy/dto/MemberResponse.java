package com.clasificacion.platformapi.tenancy.dto;

public record MemberResponse(String user_id, String email, String role, long created_at) {
}
