package com.clasificacion.platformapi.tenancy.service;

import com.clasificacion.platformapi.auth.exception.InvalidCredentialsException;
import com.clasificacion.platformapi.auth.repository.JdbcUserRepository;
import com.clasificacion.platformapi.auth.service.JwtTokenService;
import com.clasificacion.platformapi.security.OrgRole;
import com.clasificacion.platformapi.security.OrgRoleGuard;
import com.clasificacion.platformapi.tenancy.domain.Membership;
import com.clasificacion.platformapi.tenancy.domain.OrgMember;
import com.clasificacion.platformapi.tenancy.exception.MemberException;
import com.clasificacion.platformapi.tenancy.repository.JdbcMembershipRepository;
import com.clasificacion.platformapi.tenancy.repository.JdbcOrganizationRepository;
import java.util.List;
import java.util.Locale;
import org.springframework.context.ApplicationEventPublisher;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * Miembros de una organizacion (admin | operator).
 *
 * Alta solo de usuarios ya registrados: si el email no existe se responde 404 y la consola
 * debe pedir que la persona se registre primero (no hay invitaciones pendientes ni correo).
 * Invariante: la organizacion nunca queda sin al menos un admin (degradar o quitar al
 * ultimo admin responde 409).
 */
@Service
public class OrgMembersService {
    static final String LAST_ADMIN_MESSAGE = "La organizacion debe conservar al menos un admin";

    private final JwtTokenService tokenService;
    private final JdbcUserRepository users;
    private final JdbcOrganizationRepository organizations;
    private final JdbcMembershipRepository memberships;
    private final ApplicationEventPublisher events;

    public OrgMembersService(
        JwtTokenService tokenService,
        JdbcUserRepository users,
        JdbcOrganizationRepository organizations,
        JdbcMembershipRepository memberships,
        ApplicationEventPublisher events
    ) {
        this.tokenService = tokenService;
        this.users = users;
        this.organizations = organizations;
        this.memberships = memberships;
        this.events = events;
    }

    public List<OrgMember> list(String authorization, String orgId) {
        authorize(authorization, orgId);
        return memberships.listMembers(orgId).stream().map(OrgMembersService::normalized).toList();
    }

    @Transactional
    public OrgMember add(String authorization, String orgId, String email, String rawRole) {
        authorize(authorization, orgId);
        OrgRole role = parseRole(rawRole);
        String normalizedEmail = email == null ? "" : email.trim().toLowerCase(Locale.ROOT);
        var user = users.findByEmail(normalizedEmail).orElseThrow(() -> new MemberException(
            HttpStatus.NOT_FOUND,
            "No existe un usuario registrado con ese email. Pidele que se registre y vuelve a agregarlo"
        ));
        if (memberships.find(user.userId(), orgId).isPresent()) {
            throw new MemberException(HttpStatus.CONFLICT, "El usuario ya es miembro de la organizacion");
        }
        memberships.add(user.userId(), orgId, role.value());
        events.publishEvent(new MembershipChangedEvent(orgId, user.userId()));
        return findMember(orgId, user.userId());
    }

    @Transactional
    public OrgMember updateRole(String authorization, String orgId, String userId, String rawRole) {
        authorize(authorization, orgId);
        OrgRole role = parseRole(rawRole);
        Membership target = requireMember(orgId, userId);
        if (OrgRole.fromStored(target.role()) == OrgRole.ADMIN && role != OrgRole.ADMIN) {
            requireAnotherAdmin(orgId);
        }
        memberships.updateRole(userId, orgId, role.value());
        events.publishEvent(new MembershipChangedEvent(orgId, userId));
        return findMember(orgId, userId);
    }

    @Transactional
    public void remove(String authorization, String orgId, String userId) {
        authorize(authorization, orgId);
        Membership target = requireMember(orgId, userId);
        if (OrgRole.fromStored(target.role()) == OrgRole.ADMIN) {
            requireAnotherAdmin(orgId);
        }
        memberships.delete(userId, orgId);
        events.publishEvent(new MembershipChangedEvent(orgId, userId));
    }

    /** Valida token + membresia del llamador en la org y aplica la regla de rol del endpoint. */
    private void authorize(String authorization, String orgId) {
        if (authorization == null || !authorization.startsWith("Bearer ")) {
            throw new InvalidCredentialsException("Authorization header faltante o invalido");
        }
        String callerId = tokenService.parseAccessToken(authorization.substring("Bearer ".length()).trim()).userId();
        if (orgId == null || organizations.findById(orgId).isEmpty()) {
            throw new MemberException(HttpStatus.NOT_FOUND, "Organizacion no encontrada");
        }
        Membership caller = memberships.find(callerId, orgId)
            .orElseThrow(() -> new MemberException(HttpStatus.FORBIDDEN, "No tienes acceso a ese org_id"));
        OrgRoleGuard.enforce(caller.role());
    }

    private Membership requireMember(String orgId, String userId) {
        return memberships.find(userId, orgId)
            .orElseThrow(() -> new MemberException(HttpStatus.NOT_FOUND, "El usuario no es miembro de la organizacion"));
    }

    private void requireAnotherAdmin(String orgId) {
        if (memberships.countAdmins(orgId) <= 1) {
            throw new MemberException(HttpStatus.CONFLICT, LAST_ADMIN_MESSAGE);
        }
    }

    private OrgMember findMember(String orgId, String userId) {
        return memberships.listMembers(orgId).stream()
            .filter(item -> item.userId().equals(userId))
            .findFirst()
            .map(OrgMembersService::normalized)
            .orElseThrow(() -> new MemberException(HttpStatus.NOT_FOUND, "El usuario no es miembro de la organizacion"));
    }

    private static OrgRole parseRole(String rawRole) {
        try {
            return OrgRole.parse(rawRole);
        } catch (IllegalArgumentException exc) {
            throw new MemberException(HttpStatus.BAD_REQUEST, exc.getMessage());
        }
    }

    private static OrgMember normalized(OrgMember member) {
        return new OrgMember(member.userId(), member.email(), OrgRole.normalize(member.role()), member.createdAt());
    }
}
