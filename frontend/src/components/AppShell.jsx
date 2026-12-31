"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import {
  LayoutDashboard,
  Bot,
  PhoneCall,
  History,
  Plus,
  LogOut,
  PhoneForwarded,
  MessageCircle,
  BarChart3,
  Menu,
  X,
} from "lucide-react";
import {
  apiUrl,
  clearAuthSession,
  getAuthToken,
  getStoredUser,
} from "@/lib/api";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/analytics", label: "Analytics", icon: BarChart3 },
  { href: "/agents", label: "Agents & KB", icon: Bot },
  { href: "/call", label: "Test call", icon: PhoneCall },
  { href: "/telephony", label: "Phone & SIP", icon: PhoneForwarded },
  { href: "/whatsapp", label: "WhatsApp", icon: MessageCircle },
  { href: "/sessions", label: "Call logs", icon: History },
];

const AppContext = createContext({
  user: null,
  agents: [],
  activeAgent: null,
  setActiveAgent: () => {},
  refreshAgents: async () => {},
  botStatus: "checking",
});

export function useAppShell() {
  return useContext(AppContext);
}

export default function AppShell({ children }) {
  const pathname = usePathname();
  const router = useRouter();
  const [authChecked, setAuthChecked] = useState(false);
  const [user, setUser] = useState(null);
  const [botStatus, setBotStatus] = useState("checking");
  const [agents, setAgents] = useState([]);
  const [activeAgent, setActiveAgentState] = useState(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const setActiveAgent = useCallback((agent) => {
    setActiveAgentState(agent);
    try {
      if (agent) localStorage.setItem("carevoice-active-agent", JSON.stringify(agent));
      else localStorage.removeItem("carevoice-active-agent");
    } catch {
      // ignore storage errors
    }
  }, []);

  const refreshAgents = useCallback(async () => {
    const token = getAuthToken();
    if (!token) return [];
    try {
      const res = await fetch(apiUrl("/api/agents"), {
        cache: "no-store",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) return [];
      const list = await res.json();
      setAgents(list);
      const current = list.find((a) => a.is_active) || list[0] || null;
      setActiveAgent(current);
      return list;
    } catch {
      return [];
    }
  }, [setActiveAgent]);

  const normalizedPath = (pathname || "/").replace(/\/+$/, "") || "/";
  const isLogin = normalizedPath === "/login";
  const isOnboarding = normalizedPath === "/onboarding";

  useEffect(() => {
    if (isLogin) {
      setAuthChecked(true);
      return;
    }

    let active = true;
    const verifyAndLoad = async () => {
      const token = getAuthToken();
      if (!token) {
        router.replace("/login");
        return;
      }

      const cached = getStoredUser();
      if (cached && active) setUser(cached);

      try {
        const [meRes, statusRes, agentsRes] = await Promise.all([
          fetch(apiUrl("/api/auth/me"), {
            headers: { Authorization: `Bearer ${token}` },
            cache: "no-store",
          }),
          fetch(apiUrl("/status"), { cache: "no-store" }).catch(() => null),
          fetch(apiUrl("/api/agents"), {
            cache: "no-store",
            headers: { Authorization: `Bearer ${token}` },
          }).catch(() => null),
        ]);
        if (!active) return;
        if (!meRes.ok) {
          clearAuthSession();
          router.replace("/login");
          return;
        }
        const me = await meRes.json();
        setUser(me);
        setAuthChecked(true);
        setBotStatus(statusRes && statusRes.ok ? "ready" : "offline");
        if (agentsRes && agentsRes.ok) {
          const list = await agentsRes.json();
          setAgents(list);
          setActiveAgent(list.find((a) => a.is_active) || list[0] || null);
        }
      } catch {
        if (active) setAuthChecked(true);
      }
    };

    verifyAndLoad();
    return () => {
      active = false;
    };
  }, [isLogin, router]);

  useEffect(() => {
    setMobileMenuOpen(false);
  }, [pathname]);

  const handleSignOut = () => {
    clearAuthSession();
    setUser(null);
    setActiveAgent(null);
    router.replace("/login");
  };

  if (isLogin) {
    return <div className="min-h-screen bg-[#F6F8F9] text-[#18222B]">{children}</div>;
  }

  if (!authChecked) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#F6F8F9] text-sm text-[#566573]">
        Checking session…
      </div>
    );
  }

  if (isOnboarding) {
    return <div className="min-h-screen bg-[#F6F8F9] text-[#18222B]">{children}</div>;
  }

  return (
    <AppContext.Provider
      value={{ user, agents, activeAgent, setActiveAgent, refreshAgents, botStatus }}
    >
    <div className="flex h-[100dvh] overflow-hidden bg-[#F6F8F9] text-[#18222B]">
      {/* Flat Desk-Ledger Sidebar */}
      <aside className="hidden h-full w-56 shrink-0 flex-col border-r border-[#DCE3E8] bg-white md:flex">
        {/* Brand */}
        <div className="border-b border-[#DCE3E8] px-5 py-4">
          <Link href="/" className="block">
            <div className="text-[15px] font-semibold tracking-tight text-[#18222B]">
              CareVoice
            </div>
            <div className="truncate text-xs text-[#566573]">
              {user?.hospital_name || "Reception console"}
            </div>
          </Link>
        </div>

        {/* Navigation with 3px left teal rule on active item */}
        <nav className="flex-1 overflow-y-auto py-3">
          {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
            const isActive = href === "/" ? normalizedPath === "/" : normalizedPath.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                className={`flex items-center gap-2.5 border-l-[3px] px-4 py-2 text-sm transition-colors ${
                  isActive
                    ? "border-[#0F6E6E] bg-[#EBF4F4] font-medium text-[#0F6E6E]"
                    : "border-transparent text-[#566573] hover:bg-[#F6F8F9] hover:text-[#18222B]"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" strokeWidth={1.75} />
                <span className="truncate">{label}</span>
              </Link>
            );
          })}

          <div className="mx-4 my-3 h-px bg-[#DCE3E8]" />

          <Link
            href="/onboarding"
            className="flex items-center gap-2.5 border-l-[3px] border-transparent px-4 py-2 text-sm text-[#18222B] hover:bg-[#F6F8F9]"
          >
            <Plus className="h-4 w-4 shrink-0 text-[#0F6E6E]" strokeWidth={1.9} />
            <span>New agent</span>
          </Link>
        </nav>

        {/* Bottom status & account */}
        <div className="space-y-3 border-t border-[#DCE3E8] px-4 py-3.5 text-xs">
          <div className="flex items-center justify-between text-[#566573]">
            <span>Voice engine</span>
            <span className="inline-flex items-center gap-1.5 font-medium text-[#18222B]">
              <span
                className={`h-2 w-2 rounded-full ${
                  botStatus === "ready"
                    ? "bg-[#0F6E6E]"
                    : botStatus === "offline"
                      ? "bg-[#A82A2A]"
                      : "bg-[#A66300]"
                }`}
              />
              {botStatus === "ready" ? "Ready" : botStatus === "offline" ? "Offline" : "Checking"}
            </span>
          </div>

          {activeAgent && (
            <div className="border-t border-[#DCE3E8] pt-2.5">
              <div className="text-[#566573]">Active receptionist</div>
              <Link
                href="/call"
                className="mt-0.5 block truncate font-medium text-[#0F6E6E] hover:underline"
              >
                {activeAgent.agent_name} — {activeAgent.business_name}
              </Link>
            </div>
          )}

          {user && (
            <div className="flex items-center justify-between gap-2 border-t border-[#DCE3E8] pt-2.5">
              <div className="min-w-0">
                <div className="truncate font-medium text-[#18222B]">
                  {user.full_name || user.hospital_name || "Account"}
                </div>
                <div className="truncate text-[11px] text-[#566573]">{user.email}</div>
              </div>
              <button
                type="button"
                onClick={handleSignOut}
                className="rounded p-1.5 text-[#566573] hover:bg-[#F6F8F9] hover:text-[#A82A2A]"
                title="Sign out"
                aria-label="Sign out"
              >
                <LogOut className="h-4 w-4" strokeWidth={1.75} />
              </button>
            </div>
          )}
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Mobile header */}
        <header className="relative z-30 flex h-12 shrink-0 items-center justify-between border-b border-[#DCE3E8] bg-white px-4 md:hidden">
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => setMobileMenuOpen((v) => !v)}
              className="-ml-1.5 rounded p-1.5 text-[#18222B] hover:bg-[#F6F8F9]"
              aria-label="Toggle navigation menu"
            >
              {mobileMenuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
            </button>
            <Link href="/" className="text-sm font-semibold text-[#18222B]">
              CareVoice
            </Link>
          </div>
          <div className="flex items-center gap-3 text-xs">
            <span className="inline-flex items-center gap-1.5 text-[#566573]">
              <span
                className={`h-2 w-2 rounded-full ${
                  botStatus === "ready" ? "bg-[#0F6E6E]" : "bg-[#A82A2A]"
                }`}
              />
              {botStatus === "ready" ? "Ready" : "Offline"}
            </span>
          </div>
        </header>

        {/* Mobile slide-down menu (all 7 routes + New agent + Account) */}
        {mobileMenuOpen && (
          <div className="fixed inset-0 top-12 z-40 flex flex-col bg-white md:hidden">
            <nav className="flex-1 overflow-y-auto py-2">
              {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
                const isActive = href === "/" ? normalizedPath === "/" : normalizedPath.startsWith(href);
                return (
                  <Link
                    key={href}
                    href={href}
                    onClick={() => setMobileMenuOpen(false)}
                    className={`flex items-center gap-3 border-l-[3px] px-5 py-3 text-sm ${
                      isActive
                        ? "border-[#0F6E6E] bg-[#EBF4F4] font-medium text-[#0F6E6E]"
                        : "border-transparent text-[#18222B] hover:bg-[#F6F8F9]"
                    }`}
                  >
                    <Icon className="h-4 w-4 shrink-0" strokeWidth={1.75} />
                    <span>{label}</span>
                  </Link>
                );
              })}
              <div className="mx-5 my-2 h-px bg-[#DCE3E8]" />
              <Link
                href="/onboarding"
                onClick={() => setMobileMenuOpen(false)}
                className="flex items-center gap-3 border-l-[3px] border-transparent px-5 py-3 text-sm text-[#18222B] hover:bg-[#F6F8F9]"
              >
                <Plus className="h-4 w-4 shrink-0 text-[#0F6E6E]" strokeWidth={1.9} />
                <span>New agent</span>
              </Link>
            </nav>
            <div className="space-y-2 border-t border-[#DCE3E8] px-5 py-4 text-xs">
              {activeAgent && (
                <div>
                  <div className="text-[#566573]">Active receptionist</div>
                  <div className="font-medium text-[#0F6E6E]">
                    {activeAgent.agent_name} — {activeAgent.business_name}
                  </div>
                </div>
              )}
              {user && (
                <div className="flex items-center justify-between gap-2 pt-2">
                  <div className="min-w-0">
                    <div className="truncate font-medium text-[#18222B]">
                      {user.full_name || user.hospital_name || "Account"}
                    </div>
                    <div className="truncate text-[11px] text-[#566573]">{user.email}</div>
                  </div>
                  <button
                    type="button"
                    onClick={handleSignOut}
                    className="btn-secondary px-3 py-1.5 text-xs text-[#A82A2A]"
                  >
                    Sign out
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        <main className="flex-1 overflow-y-auto">{children}</main>

        {/* Mobile bottom nav (scrollable strip if narrow) */}
        <nav className="flex shrink-0 items-center justify-between overflow-x-auto border-t border-[#DCE3E8] bg-white px-1 py-1.5 md:hidden">
          {NAV_ITEMS.filter((i) =>
            ["/", "/agents", "/call", "/whatsapp", "/sessions"].includes(i.href),
          ).map(({ href, label, icon: Icon }) => {
            const isActive = href === "/" ? normalizedPath === "/" : normalizedPath.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                className={`flex min-w-0 flex-1 flex-col items-center gap-0.5 px-1 py-1 text-[10px] ${
                  isActive ? "font-medium text-[#0F6E6E]" : "text-[#566573]"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" strokeWidth={1.75} />
                <span className="truncate">{label.split(" ")[0]}</span>
              </Link>
            );
          })}
        </nav>
      </div>
    </div>
    </AppContext.Provider>
  );
}
