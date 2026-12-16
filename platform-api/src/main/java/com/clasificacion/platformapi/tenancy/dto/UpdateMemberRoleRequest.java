package com.clasificacion.platformapi.tenancy.dto;

import jakarta.validation.constraints.NotBlank;

public record UpdateMemberRoleRequest(@NotBlank String role) {
}
