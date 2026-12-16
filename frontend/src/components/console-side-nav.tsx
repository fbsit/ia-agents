"use client";

import { Button } from "primereact/button";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { getPlatformMe } from "@/lib/billing-api";
import { readSession } from "@/lib/session";
import { logoutSession } from "@/components/session-keeper";
import "./console-side-nav-sub.css";

type NavItem = {
  href: string;
  label: string;
  icon: string;
  isActive: (pathname: string) => boolean;
  /** Fase 23: sub-item (se dibuja indentado bajo el item anterior). */
  sub?: boolean;
};

const DEFAULT_NAV_ITEMS: NavItem[] = [
  {
    href: "/dashboard",
    label: "Dashboard",
    icon: "pi-th-large",
    isActive: (pathname) => pathname === "/dashboard",
  },
  {
    href: "/tenants",
    label: "Tenants",
    icon: "pi-building",
    isActive: (pathname) => pathname === "/tenants" || pathname.startsWith("/tenants/"),
  },
  {
    href: "/agents",
    label: "Agentes",
    icon: "pi-microchip-ai",
    isActive: (pathname) => pathname.startsWith("/agents"),
  },
  {
    href: "/skills",
    label: "Skills",
    icon: "pi-bolt",
    isActive: (pathname) => pathname === "/skills",
  },
  {
    href: "/flows",
    label: "Flows",
    icon: "pi-sitemap",
    isActive: (pathname) => pathname === "/flows" || (pathname.startsWith("/flows/") && !pathname.startsWith("/flows/comercio")),
  },
  {
    href: "/flows/comercio",
    label: "Flujos de compra",
    icon: "pi-shopping-cart",
    isActive: (pathname) => pathname.startsWith("/flows/comercio"),
    sub: true,
  },

  {
    href: "/configuracion",
    label: "Configuración",
    icon: "pi-cog",
    isActive: (pathname) => pathname === "/configuracion",
  },
  {
    href: "/configuracion/plan",
    label: "Plan y facturación",
    icon: "pi-credit-card",
    isActive: (pathname) => pathname === "/configuracion/plan",
    sub: true,
  },
];

const PLATFORM_NAV_ITEM: NavItem = {
  href: "/plataforma",
  label: "Plataforma",
  icon: "pi-globe",
  isActive: (pathname) => pathname === "/plataforma",
};

const PLATFORM_ADMIN_KEY = "platform_admin";

/** Preferencia visual de la barra lateral: null = automatico segun el ancho. */
type SidebarPreference = "collapsed" | "expanded" | null;

function withCompanyId(path: string, companyId: string | null): string {
  if (!companyId) {
    return path;
  }
  return `${path}?company_id=${encodeURIComponent(companyId)}`;
}

/** Atajos de la barra: Alt+N (Option+N en Mac). Ctrl/Cmd+N lo toma el navegador para cambiar de pestaña. */
function isMacPlatform(): boolean {
  if (typeof navigator === "undefined") {
    return false;
  }
  const data = (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData;
  const platform = data?.platform || navigator.platform || navigator.userAgent;
  return /mac|iphone|ipad/i.test(platform);
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

function BrandMark() {
  return (
    <svg viewBox="0 0 32 32" width="28" height="28" aria-hidden="true" className="console-brand-mark">
      <rect x="1" y="1" width="30" height="30" rx="5" fill="#0E1729" stroke="#1E2E4A" />
      <path d="M9 21 L16 8 L23 21" fill="none" stroke="#00F0FF" strokeWidth="2" strokeLinejoin="round" />
      <path d="M12 17 H20" stroke="#8B5CF6" strokeWidth="2" strokeLinecap="round" />
      <circle cx="16" cy="24" r="1.6" fill="#00F0FF" />
    </svg>
  );
}

export function ConsoleSideNav() {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const router = useRouter();
  const [sidebarPreference, setSidebarPreference] = useState<SidebarPreference>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  // Admin de la plataforma (PLATFORM_ADMIN_EMAILS): ve el item "Plataforma". Se consulta una vez por sesion del navegador.
  const [platformAdmin, setPlatformAdmin] = useState(false);

  useEffect(() => {
    const cached = window.sessionStorage.getItem(PLATFORM_ADMIN_KEY);
    if (cached !== null) {
      const timer = window.setTimeout(() => setPlatformAdmin(cached === "1"), 0);
      return () => window.clearTimeout(timer);
    }
    const session = readSession();
    if (!session) return;
    let cancelled = false;
    getPlatformMe(session.accessToken)
      .then((me) => {
        window.sessionStorage.setItem(PLATFORM_ADMIN_KEY, me.platform_admin ? "1" : "0");
        if (!cancelled) setPlatformAdmin(me.platform_admin);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);
  const email = useSyncExternalStore(
    () => () => undefined,
    () => {
      if (typeof window === "undefined") {
        return "";
      }
      return readSession()?.email ?? "";
    },
    () => ""
  );

  const displayName = useMemo(() => {
    const safeEmail = email.trim();
    if (!safeEmail) {
      return "Usuario";
    }
    const local = safeEmail.split("@")[0] ?? safeEmail;
    return local
      .split(/[._-]+/)
      .filter(Boolean)
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(" ");
  }, [email]);

  const initials = useMemo(() => {
    const words = displayName.split(" ").filter(Boolean);
    if (words.length === 0) {
      return "U";
    }
    if (words.length === 1) {
      return words[0].slice(0, 2).toUpperCase();
    }
    return `${words[0][0] ?? ""}${words[1][0] ?? ""}`.toUpperCase();
  }, [displayName]);

  const agentId = useMemo(() => {
    const match = pathname.match(/^\/agents\/([^/]+)/);
    return match?.[1] ?? null;
  }, [pathname]);

  const companyId = searchParams.get("company_id");

  const agentNavItems = useMemo<NavItem[]>(() => {
    if (!agentId) {
      return [];
    }
    return [
      {
        href: withCompanyId(`/agents/${agentId}/metrics`, companyId),
        label: "Métricas",
        icon: "pi-chart-line",
        isActive: (path) => path.includes(`/agents/${agentId}/metrics`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/knowledge`, companyId),
        label: "Conocimiento e índice",
        icon: "pi-database",
        isActive: (path) => path.includes(`/agents/${agentId}/knowledge`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/evaluacion`, companyId),
        label: "Evaluación RAG",
        icon: "pi-check-square",
        isActive: (path) => path.includes(`/agents/${agentId}/evaluacion`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/conversaciones`, companyId),
        label: "Conversaciones",
        icon: "pi-comments",
        isActive: (path) => path.includes(`/agents/${agentId}/conversaciones`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/playground`, companyId),
        label: "Probar",
        icon: "pi-play",
        isActive: (path) => path.includes(`/agents/${agentId}/playground`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/herramientas`, companyId),
        label: "Herramientas",
        icon: "pi-wrench",
        isActive: (path) => path.includes(`/agents/${agentId}/herramientas`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/voz`, companyId),
        label: "Voz",
        icon: "pi-microphone",
        isActive: (path) => path.includes(`/agents/${agentId}/voz`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/memoria`, companyId),
        label: "Memoria",
        icon: "pi-bookmark",
        isActive: (path) => path.includes(`/agents/${agentId}/memoria`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/biblioteca`, companyId),
        label: "Biblioteca",
        icon: "pi-book",
        isActive: (path) => path.includes(`/agents/${agentId}/biblioteca`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/rutinas`, companyId),
        label: "Rutinas",
        icon: "pi-clock",
        isActive: (path) => path.includes(`/agents/${agentId}/rutinas`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/tareas`, companyId),
        label: "Tareas",
        icon: "pi-briefcase",
        isActive: (path) => path.includes(`/agents/${agentId}/tareas`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/setup`, companyId),
        label: "Setup",
        icon: "pi-sliders-h",
        isActive: (path) => path.includes(`/agents/${agentId}/setup`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/versiones`, companyId),
        label: "Versiones",
        icon: "pi-history",
        isActive: (path) => path.includes(`/agents/${agentId}/versiones`),
      },
      {
        href: withCompanyId(`/agents/${agentId}/deploy`, companyId),
        label: "Deploy",
        icon: "pi-cloud-upload",
        isActive: (path) => path.includes(`/agents/${agentId}/deploy`),
      },
      {
        href: "/agents",
        label: "Volver a agentes",
        icon: "pi-arrow-left",
        isActive: (path) => path === "/agents",
      },
    ];
  }, [agentId, companyId]);

  const navItems = useMemo(
    () => (agentNavItems.length > 0 ? agentNavItems : platformAdmin ? [...DEFAULT_NAV_ITEMS, PLATFORM_NAV_ITEM] : DEFAULT_NAV_ITEMS),
    [agentNavItems, platformAdmin]
  );
  const navTitle = agentNavItems.length > 0 ? "Agente" : "Consola";
  const activeItem = navItems.find((item) => item.isActive(pathname));
  const workspaceLabel = companyId ?? "Consola principal";
  const isMac = useSyncExternalStore(
    () => () => undefined,
    isMacPlatform,
    () => false
  );
  const hotkeyPrefix = isMac ? "⌥" : "Alt+";
  const hotkeyItems = useMemo(
    () =>
      navItems
        .filter((item) => !(agentNavItems.length > 0 && item.href === "/agents"))
        .slice(0, 9),
    [navItems, agentNavItems.length]
  );

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
        return;
      }
      if (isTypingTarget(event.target)) {
        return;
      }
      // event.code y no event.key: en Mac Option+1 escribe "¡".
      const match = /^(?:Digit|Numpad)([1-9])$/.exec(event.code);
      if (!match) {
        return;
      }
      const item = hotkeyItems[Number(match[1]) - 1];
      if (!item) {
        return;
      }
      event.preventDefault();
      setMobileOpen(false);
      router.push(item.href);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [hotkeyItems, router]);

  const handleLogout = () => {
    void logoutSession().finally(() => router.replace("/"));
  };

  const toggleSidebar = () => {
    setSidebarPreference((current) => {
      if (current !== null) {
        return current === "collapsed" ? "expanded" : "collapsed";
      }
      // Sin preferencia: el ancho decide el modo actual (iconos en tablet, completo en desktop).
      const autoCollapsed =
        typeof window !== "undefined" && window.matchMedia("(max-width: 1279px)").matches;
      return autoCollapsed ? "expanded" : "collapsed";
    });
  };

  const sideClasses = [
    "console-side-nav",
    sidebarPreference === "collapsed" ? "is-collapsed" : "",
    sidebarPreference === "expanded" ? "is-expanded" : "",
    mobileOpen ? "is-open" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <>
      <header className="console-top-nav" aria-label="Barra principal">
        <div className="console-top-left">
          <button
            type="button"
            className="console-menu-btn"
            aria-label={mobileOpen ? "Cerrar menú" : "Abrir menú"}
            aria-expanded={mobileOpen}
            aria-controls="console-side-nav"
            onClick={() => setMobileOpen((open) => !open)}
          >
            <i className={`pi ${mobileOpen ? "pi-times" : "pi-bars"}`} aria-hidden="true" />
          </button>

          <Link href="/dashboard" className="console-brand-link">
            <BrandMark />
            <span className="console-brand-text">
              Agent Platform <span>Console</span>
            </span>
          </Link>

          <span className="console-top-crumb" aria-hidden="true">
            <span>/</span> {navTitle}
            {activeItem ? (
              <>
                {" "}
                <span>/</span> <strong>{activeItem.label}</strong>
              </>
            ) : null}
          </span>
        </div>

        <div className="console-top-user">
          <div className="console-top-user-meta">
            <strong>{displayName}</strong>
            <span>{email || "sin email"}</span>
          </div>
          <div className="console-top-avatar" aria-hidden="true">
            {initials}
          </div>
        </div>
      </header>

      <div
        className={`console-drawer-backdrop${mobileOpen ? " is-open" : ""}`}
        aria-hidden="true"
        onClick={() => setMobileOpen(false)}
      />

      <aside id="console-side-nav" className={sideClasses} aria-label="Navegación principal">
        <div className="console-side-head">
          <div className="console-workspace-pill" title={`Espacio de trabajo: ${workspaceLabel}`}>
            <span className="console-workspace-dot" aria-hidden="true" />
            <span className="console-workspace-copy">
              <span className="console-workspace-label">Espacio de trabajo</span>
              <strong>{workspaceLabel}</strong>
            </span>
          </div>
          <button
            type="button"
            className="console-sidebar-toggle"
            onClick={toggleSidebar}
            aria-label="Contraer o expandir barra lateral"
            title="Contraer o expandir barra lateral"
          >
            <i className="pi pi-angle-double-left" aria-hidden="true" />
          </button>
        </div>

        <p className="console-side-kicker">{navTitle}</p>

        <nav className="console-side-links">
          {navItems.map((item) => {
            const active = item.isActive(pathname);
            const hotkeyIndex = hotkeyItems.indexOf(item);
            const hotkey = hotkeyIndex >= 0 ? `${hotkeyPrefix}${hotkeyIndex + 1}` : null;
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`console-side-link${item.sub ? " console-side-link--sub" : ""}${active ? " is-active" : ""}`}
                aria-current={active ? "page" : undefined}
                title={hotkey ? `${item.label} (${hotkey})` : item.label}
                onClick={() => setMobileOpen(false)}
              >
                <i className={`pi ${item.icon}`} aria-hidden="true" />
                <span className="console-side-link-label">{item.label}</span>
                {hotkey ? (
                  <kbd className="console-side-hotkey" aria-hidden="true">
                    {hotkey}
                  </kbd>
                ) : null}
              </Link>
            );
          })}
        </nav>

        <div className="console-side-footer">
          <Button
            label="Cerrar sesión"
            icon="pi pi-sign-out"
            severity="secondary"
            onClick={handleLogout}
            className="console-action-btn console-side-logout"
          />
        </div>
      </aside>
    </>
  );
}
