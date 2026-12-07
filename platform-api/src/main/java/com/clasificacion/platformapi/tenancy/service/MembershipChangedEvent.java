package com.clasificacion.platformapi.tenancy.service;

/** Se publica al agregar, cambiar de rol o quitar un miembro (invalida caches de identidad). */
public record MembershipChangedEvent(String orgId, String userId) {
}
