package com.clasificacion.platformapi.tenancy.controller;

import com.clasificacion.platformapi.tenancy.domain.OrgMember;
import com.clasificacion.platformapi.tenancy.dto.AddMemberRequest;
import com.clasificacion.platformapi.tenancy.dto.CreateOrgResponse;
import com.clasificacion.platformapi.tenancy.dto.MemberResponse;
import com.clasificacion.platformapi.tenancy.dto.OnboardingRequest;
import com.clasificacion.platformapi.tenancy.dto.OrganizationResponse;
import com.clasificacion.platformapi.tenancy.dto.RemoveMemberResponse;
import com.clasificacion.platformapi.tenancy.dto.UpdateMemberRoleRequest;
import com.clasificacion.platformapi.tenancy.service.OrgMembersService;
import com.clasificacion.platformapi.tenancy.service.TenancyService;
import jakarta.validation.Valid;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping
public class TenancyController {
    private final TenancyService tenancyService;
    private final OrgMembersService membersService;

    public TenancyController(TenancyService tenancyService, OrgMembersService membersService) {
        this.tenancyService = tenancyService;
        this.membersService = membersService;
    }

    /** Cualquier usuario autenticado puede crear una org; queda como su admin. */
    @PostMapping("/orgs")
    public CreateOrgResponse createOrganization(
        @Valid @RequestBody OnboardingRequest request,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        var organization = tenancyService.createOrganization(
            authorization,
            request.organization_name(),
            request.company_id()
        );
        return new CreateOrgResponse(organization.orgId(), organization.companyId(), organization.name());
    }

    @GetMapping("/orgs")
    public List<OrganizationResponse> listOrganizations(
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return tenancyService.listOrganizations(authorization).stream()
            .map(item -> new OrganizationResponse(item.orgId(), item.name(), item.companyId(), item.role()))
            .toList();
    }

    // --- Miembros: lectura para operator; alta, cambio de rol y baja para admin (regla por defecto) ---

    @GetMapping("/orgs/{orgId}/members")
    public List<MemberResponse> listMembers(
        @PathVariable String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return membersService.list(authorization, orgId).stream().map(TenancyController::toResponse).toList();
    }

    @PostMapping("/orgs/{orgId}/members")
    @ResponseStatus(HttpStatus.CREATED)
    public MemberResponse addMember(
        @PathVariable String orgId,
        @Valid @RequestBody AddMemberRequest request,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return toResponse(membersService.add(authorization, orgId, request.email(), request.role()));
    }

    @PatchMapping("/orgs/{orgId}/members/{userId}")
    public MemberResponse updateMemberRole(
        @PathVariable String orgId,
        @PathVariable String userId,
        @Valid @RequestBody UpdateMemberRoleRequest request,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return toResponse(membersService.updateRole(authorization, orgId, userId, request.role()));
    }

    @DeleteMapping("/orgs/{orgId}/members/{userId}")
    public RemoveMemberResponse removeMember(
        @PathVariable String orgId,
        @PathVariable String userId,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        membersService.remove(authorization, orgId, userId);
        return new RemoveMemberResponse("removed", orgId, userId);
    }

    private static MemberResponse toResponse(OrgMember member) {
        return new MemberResponse(member.userId(), member.email(), member.role(), member.createdAt());
    }
}
