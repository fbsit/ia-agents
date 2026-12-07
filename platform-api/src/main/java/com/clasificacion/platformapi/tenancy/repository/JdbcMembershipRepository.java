package com.clasificacion.platformapi.tenancy.repository;

import com.clasificacion.platformapi.tenancy.domain.Membership;
import com.clasificacion.platformapi.tenancy.domain.OrgMember;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

@Repository
public class JdbcMembershipRepository {
    private final JdbcTemplate jdbcTemplate;

    public JdbcMembershipRepository(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    public void add(String userId, String orgId, String role) {
        jdbcTemplate.update(
            """
            INSERT INTO memberships (user_id, org_id, role, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, org_id) DO UPDATE SET
              role = excluded.role
            """,
            userId,
            orgId,
            role,
            Instant.now().getEpochSecond()
        );
    }

    public List<Membership> listByUserId(String userId) {
        return jdbcTemplate.query(
            "SELECT user_id, org_id, role FROM memberships WHERE user_id = ? ORDER BY created_at ASC",
            (rs, rowNum) -> new Membership(
                rs.getString("user_id"),
                rs.getString("org_id"),
                rs.getString("role")
            ),
            userId
        );
    }

    public Optional<Membership> find(String userId, String orgId) {
        return jdbcTemplate.query(
            "SELECT user_id, org_id, role FROM memberships WHERE user_id = ? AND org_id = ?",
            (rs, rowNum) -> new Membership(rs.getString("user_id"), rs.getString("org_id"), rs.getString("role")),
            userId,
            orgId
        ).stream().findFirst();
    }

    public List<OrgMember> listMembers(String orgId) {
        return jdbcTemplate.query(
            """
            SELECT m.user_id, u.email, m.role, m.created_at
            FROM memberships m
            JOIN users u ON u.user_id = m.user_id
            WHERE m.org_id = ?
            ORDER BY m.created_at ASC, u.email ASC
            """,
            (rs, rowNum) -> new OrgMember(
                rs.getString("user_id"),
                rs.getString("email"),
                rs.getString("role"),
                rs.getLong("created_at")
            ),
            orgId
        );
    }

    /** Admins de la org (incluye el valor historico 'owner'). */
    public int countAdmins(String orgId) {
        Integer count = jdbcTemplate.queryForObject(
            "SELECT COUNT(*) FROM memberships WHERE org_id = ? AND role IN ('admin', 'owner')",
            Integer.class,
            orgId
        );
        return count == null ? 0 : count;
    }

    public void updateRole(String userId, String orgId, String role) {
        jdbcTemplate.update("UPDATE memberships SET role = ? WHERE user_id = ? AND org_id = ?", role, userId, orgId);
    }

    public void delete(String userId, String orgId) {
        jdbcTemplate.update("DELETE FROM memberships WHERE user_id = ? AND org_id = ?", userId, orgId);
    }
}
