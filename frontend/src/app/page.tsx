"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  formatCartItem,
  formatCartMoney,
  isCartResponse,
} from "./cart-display.mjs";
import type { CartResponse } from "./cart-display.mjs";

type Account = {
  id: string;
  email: string;
  linked: boolean;
};

type MCPTokenMetadata = {
  id: string;
  created_at: string;
  expires_at: string | null;
  revoked_at: string | null;
};
type MCPTokenCreated = MCPTokenMetadata & { token: string };
type ChatMessage = { role: "user" | "model"; content: string };
type Preview = {
  preview_id: string;
  restaurant: { id: string; name: string; city: string; cuisine: string };
  items: { dish_id: string; name: string; quantity: number; unit_price: string; line_total: string }[];
  subtotal: string;
  requires_additional_confirmation: boolean;
  expires_at: string;
};
type ToolResult = { name: string; summary: string; data: Record<string, unknown> };
type AgentResponse = { reply: string; tool_calls: ToolResult[] };
type OrderResult = {
  status: "placed" | "pending_review";
  order_id: string | null;
  approval_url: string | null;
  restaurant: { name: string };
  subtotal: string;
  message: string;
};

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...init?.headers,
    },
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof payload.detail === "string" ? payload.detail : "Request failed.");
  }
  return payload as T;
}

export default function Home() {
  const [account, setAccount] = useState<Account | null>(null);
  const [csrf, setCsrf] = useState("");
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [mcpTokens, setMcpTokens] = useState<MCPTokenMetadata[]>([]);
  const [createdMcpToken, setCreatedMcpToken] = useState<MCPTokenCreated | null>(null);
  const [tokenError, setTokenError] = useState("");
  const [tokenBusy, setTokenBusy] = useState(false);
  const [profileDiet, setProfileDiet] = useState("veg");
  const [profileCity, setProfileCity] = useState("");
  const [profileAllergens, setProfileAllergens] = useState("");
  const [profileBudget, setProfileBudget] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [chatBusy, setChatBusy] = useState(false);
  const [chatInput, setChatInput] = useState("");
  const [chatError, setChatError] = useState("");
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [toolResults, setToolResults] = useState<ToolResult[]>([]);
  const [cart, setCart] = useState<CartResponse | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [orderResult, setOrderResult] = useState<OrderResult | null>(null);

  const loadCsrf = useCallback(async () => {
    const result = await api<{ csrf_token: string }>("/api/auth/csrf");
    setCsrf(result.csrf_token);
  }, []);

  const loadMcpTokens = useCallback(async () => {
    try {
      const result = await api<{ tokens: MCPTokenMetadata[] }>("/api/auth/mcp-tokens", {
        cache: "no-store",
      });
      setMcpTokens(result.tokens);
    } catch (error) {
      setTokenError(error instanceof Error ? error.message : "Could not load MCP tokens.");
    }
  }, []);

  const refreshAccount = useCallback(async () => {
    try {
      const current = await api<Account>("/api/auth/me");
      setAccount(current);
      await loadCsrf();
      if (current.linked) {
        await loadMcpTokens();
      } else {
        setMcpTokens([]);
      }
    } catch {
      setAccount(null);
      setCsrf("");
      setMcpTokens([]);
      setCreatedMcpToken(null);
    }
  }, [loadCsrf, loadMcpTokens]);

  function resetOrderingState() {
    setChatMessages([]);
    setToolResults([]);
    setCart(null);
    setPreview(null);
    setOrderResult(null);
  }

  useEffect(() => {
    void refreshAccount();
  }, [refreshAccount]);

  async function submitAuth(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      const path = mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const result = await api<{ account: Account }>(path, {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      if (mode === "register") {
        setMode("login");
        setPassword("");
        setMessage("Account created. Sign in to continue.");
        return;
      }
      setAccount(result.account);
      setPassword("");
      resetOrderingState();
      setCreatedMcpToken(null);
      await loadCsrf();
      if (result.account.linked) {
        await loadMcpTokens();
      }
      setMessage("You are signed in.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not complete the request.");
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    setBusy(true);
    setMessage("");
    try {
      await api("/api/auth/logout", {
        method: "POST",
        headers: { "X-CSRF-Token": csrf },
      });
      setAccount(null);
      setCsrf("");
      setMcpTokens([]);
      setCreatedMcpToken(null);
      resetOrderingState();
      setMessage("You are signed out.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not sign out.");
    } finally {
      setBusy(false);
    }
  }

  async function linkAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      const result = await api<{ linked: boolean; already_linked: boolean }>(
        "/api/auth/pairing-redemption",
        {
          method: "POST",
          headers: { "X-CSRF-Token": csrf },
          body: JSON.stringify({ code: code.trim().toUpperCase() }),
        },
      );
      setCode("");
      resetOrderingState();
      setAccount((current) => current ? { ...current, linked: result.linked } : current);
      setCreatedMcpToken(null);
      if (result.linked) {
        await loadMcpTokens();
      } else {
        setMcpTokens([]);
      }
      setMessage(result.already_linked ? "This account was already linked." : "MCP account linked.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not link the account.");
    } finally {
      setBusy(false);
    }
  }

  async function unlinkAccount() {
    if (!window.confirm(
      "Unlink this website account from its MCP shopping identity? Shopping data, carts, and order history will not be deleted."
    )) {
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      await api<{ linked: boolean; already_unlinked: boolean }>("/api/auth/link", {
        method: "DELETE",
        headers: { "X-CSRF-Token": csrf },
        body: JSON.stringify({ confirm: true }),
      });
      resetOrderingState();
      setCreatedMcpToken(null);
      await refreshAccount();
      setMessage("Account unlinked. Your MCP shopping data and order history remain unchanged.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not unlink the account.");
    } finally {
      setBusy(false);
    }
  }

  async function createMcpToken(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault();
    if (!account || !csrf || tokenBusy) return;
    setTokenBusy(true);
    setTokenError("");
    setCreatedMcpToken(null);
    try {
      const profile = account.linked
        ? undefined
        : {
            diet: profileDiet,
            city: profileCity.trim(),
            allergens: profileAllergens
              .split(",")
              .map((item) => item.trim())
              .filter(Boolean),
            budget: profileBudget ? Number(profileBudget) : null,
          };
      const created = await api<MCPTokenCreated>("/api/auth/mcp-tokens", {
        method: "POST",
        headers: { "X-CSRF-Token": csrf },
        body: JSON.stringify(profile ? { profile } : {}),
        cache: "no-store",
      });
      setCreatedMcpToken(created);
      setMcpTokens((current) => [
        {
          id: created.id,
          created_at: created.created_at,
          expires_at: created.expires_at,
          revoked_at: created.revoked_at,
        },
        ...current,
      ]);
      setAccount((current) => current ? { ...current, linked: true } : current);
      setProfileCity("");
      setProfileAllergens("");
      setProfileBudget("");
    } catch (error) {
      setTokenError(error instanceof Error ? error.message : "MCP token could not be created.");
    } finally {
      setTokenBusy(false);
    }
  }

  async function revokeMcpToken(tokenId: string) {
    if (!csrf || tokenBusy) return;
    if (!window.confirm("Revoke this MCP token? Clients using it will lose access immediately.")) return;
    setTokenBusy(true);
    setTokenError("");
    try {
      const revoked = await api<MCPTokenMetadata>(`/api/auth/mcp-tokens/${tokenId}`, {
        method: "DELETE",
        headers: { "X-CSRF-Token": csrf },
        cache: "no-store",
      });
      setMcpTokens((current) => current.map((token) => token.id === revoked.id ? revoked : token));
    } catch (error) {
      setTokenError(error instanceof Error ? error.message : "MCP token could not be revoked.");
    } finally {
      setTokenBusy(false);
    }
  }

  async function copyMcpToken() {
    if (!createdMcpToken) return;
    try {
      await navigator.clipboard.writeText(createdMcpToken.token);
      setMessage("MCP token copied. Store it securely; it cannot be shown again.");
    } catch {
      setTokenError("Clipboard access failed. Copy the token from the one-time display.");
    }
  }

  async function sendMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = chatInput.trim();
    if (!text || chatBusy || busy || !csrf) return;
    setChatBusy(true);
    setChatError("");
    setChatInput("");
    const nextMessages: ChatMessage[] = [...chatMessages, { role: "user", content: text }];
    setChatMessages(nextMessages);
    try {
      const result = await api<AgentResponse>("/api/agent/chat", {
        method: "POST",
        headers: { "X-CSRF-Token": csrf },
        body: JSON.stringify({
          message: text,
          history: chatMessages.slice(-20),
        }),
      });
      setChatMessages((current) => [...current, { role: "model", content: result.reply }]);
      setToolResults(result.tool_calls);
      for (const tool of result.tool_calls) {
        if (
          (tool.name === "view_cart" || tool.name === "add_to_cart") &&
          isCartResponse(tool.data)
        ) {
          setCart(tool.data);
        }
        if (tool.name === "preview_order" && typeof tool.data.preview_id === "string") {
          setPreview(tool.data as unknown as Preview);
          setOrderResult(null);
        }
      }
    } catch (error) {
      setChatError(error instanceof Error ? error.message : "The assistant could not complete that request.");
      setChatMessages((current) => current.slice(0, -1));
      setChatInput(text);
    } finally {
      setChatBusy(false);
    }
  }

  async function confirmOrder() {
    if (!preview || !csrf || busy) return;
    if (!window.confirm(
      `Confirm this order from ${preview.restaurant.name} for INR ${preview.subtotal}?`
    )) return;
    setBusy(true);
    setChatError("");
    try {
      const result = await api<OrderResult>("/api/agent/confirm", {
        method: "POST",
        headers: { "X-CSRF-Token": csrf },
        body: JSON.stringify({ preview_id: preview.preview_id }),
      });
      setOrderResult(result);
      setPreview(null);
      setChatMessages((current) => [
        ...current,
        {
          role: "model",
          content: result.status === "placed"
            ? `Order placed. Order ID: ${result.order_id}.`
            : `${result.message} Continue on the secure approval page.`,
        },
      ]);
    } catch (error) {
      setChatError(error instanceof Error ? error.message : "Order confirmation failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="min-h-screen px-5 py-10 sm:px-8 sm:py-16">
      <div className="mx-auto max-w-6xl">
        <header className="mb-12 flex items-center justify-between">
          <a className="flex items-center gap-3 font-semibold tracking-tight" href="/">
            <span className="grid h-11 w-11 place-items-center rounded-2xl bg-leaf text-xl text-white">t</span>
            <span className="text-xl">twiggy<span className="text-leaf">genie</span></span>
          </a>
          <span className="hidden rounded-full border border-emerald-900/10 bg-white/70 px-4 py-2 text-sm text-emerald-950/70 sm:block">
            Good food, guided by you
          </span>
        </header>

        <section className="grid items-start gap-8 lg:grid-cols-[1.05fr_0.95fr]">
          <div className="pt-4 lg:pt-12">
            <p className="mb-5 text-sm font-semibold uppercase tracking-[0.22em] text-leaf">A little more personal</p>
            <h1 className="max-w-2xl text-5xl font-semibold leading-[1.06] tracking-tight sm:text-6xl">
              Your food choices, <span className="text-leaf">in good hands.</span>
            </h1>
            <p className="mt-6 max-w-xl text-lg leading-8 text-ink/65">
              Create a website account, then securely connect it to your Twiggy Genie MCP identity.
              Your account stays yours; linking never relies on matching email addresses.
            </p>
            <div className="mt-10 grid max-w-xl gap-3 sm:grid-cols-3">
              {["Private sessions", "One-time pairing", "You stay in control"].map((item) => (
                <div key={item} className="rounded-2xl border border-white bg-white/70 px-4 py-4 text-sm font-medium shadow-sm">
                  <span className="mb-3 block h-2 w-2 rounded-full bg-leaf" />
                  {item}
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-[2rem] border border-white bg-white p-6 shadow-card sm:p-9">
            {account ? (
              <div>
                <div className="flex items-start justify-between gap-4">
                  <div>
                    <p className="text-sm font-semibold uppercase tracking-[0.18em] text-leaf">Your account</p>
                    <h2 className="mt-3 text-2xl font-semibold">Welcome back</h2>
                    <p className="mt-2 break-all text-ink/60">{account.email}</p>
                  </div>
                  <div className="rounded-full bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-leaf">
                    {account.linked ? "LINKED" : "UNLINKED"}
                  </div>
                </div>
                <div className="mt-8 rounded-2xl bg-cream p-5">
                  <h3 className="font-semibold">Connect your MCP account</h3>
                  {account.linked ? (
                    <>
                      <p className="mt-2 text-sm leading-6 text-ink/65">
                        This website account is linked to a shopping identity. Unlinking will not delete its shopping data, cart, or order history.
                      </p>
                      <button
                        className="mt-5 rounded-xl border border-red-900/20 px-4 py-2.5 text-sm font-semibold text-red-800 transition hover:bg-red-50 disabled:opacity-50"
                        disabled={busy}
                        onClick={unlinkAccount}
                        type="button"
                      >
                        Unlink account
                      </button>
                    </>
                  ) : (
                    <>
                      <p className="mt-2 text-sm leading-6 text-ink/65">
                        Run <code className="rounded bg-white px-1.5 py-1">python -m app.cli pair</code> locally
                        and enter the one-time code below. It expires after five minutes.
                      </p>
                      <form className="mt-5 space-y-3" onSubmit={linkAccount}>
                        <label className="block text-sm font-medium" htmlFor="pairing-code">Pairing code</label>
                        <input
                          autoComplete="one-time-code"
                          className="w-full rounded-xl border border-ink/15 bg-white px-4 py-3 font-mono uppercase tracking-[0.16em] outline-none transition focus:border-leaf focus:ring-4 focus:ring-leaf/10"
                          id="pairing-code"
                          maxLength={16}
                          onChange={(event) => setCode(event.target.value)}
                          placeholder="16-character code"
                          required
                          value={code}
                        />
                        <button className="w-full rounded-xl bg-leaf px-5 py-3 font-semibold text-white transition hover:bg-emerald-900 disabled:opacity-50" disabled={busy || !csrf}>
                          {busy ? "Working…" : "Link account"}
                        </button>
                      </form>
                    </>
                  )}
                </div>
                <section className="mt-6 rounded-2xl border border-ink/10 bg-white p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h3 className="font-semibold">MCP access tokens</h3>
                      <p className="mt-2 text-sm leading-6 text-ink/65">
                        Create a 90-day token for your own shopping identity. The secret is shown only after creation.
                      </p>
                    </div>
                    {account.linked && (
                      <button
                        className="rounded-xl bg-leaf px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"
                        disabled={tokenBusy || !csrf}
                        onClick={() => void createMcpToken()}
                        type="button"
                      >
                        {tokenBusy ? "Creating..." : "Create token"}
                      </button>
                    )}
                  </div>

                  {!account.linked && (
                    <form className="mt-4 grid gap-3 sm:grid-cols-2" onSubmit={createMcpToken}>
                      <label className="text-sm font-medium">
                        Dietary profile
                        <select
                          className="mt-1 w-full rounded-xl border border-ink/15 bg-white px-3 py-2.5"
                          onChange={(event) => setProfileDiet(event.target.value)}
                          value={profileDiet}
                        >
                          <option value="veg">Vegetarian</option>
                          <option value="jain">Jain</option>
                          <option value="eggetarian">Eggetarian</option>
                          <option value="nonveg">Non-vegetarian</option>
                        </select>
                      </label>
                      <label className="text-sm font-medium">
                        City
                        <input
                          className="mt-1 w-full rounded-xl border border-ink/15 px-3 py-2.5"
                          maxLength={128}
                          onChange={(event) => setProfileCity(event.target.value)}
                          required
                          value={profileCity}
                        />
                      </label>
                      <label className="text-sm font-medium sm:col-span-2">
                        Allergens to avoid (comma-separated)
                        <input
                          className="mt-1 w-full rounded-xl border border-ink/15 px-3 py-2.5"
                          maxLength={300}
                          onChange={(event) => setProfileAllergens(event.target.value)}
                          placeholder="peanut, dairy"
                          value={profileAllergens}
                        />
                      </label>
                      <label className="text-sm font-medium">
                        Default budget (INR, optional)
                        <input
                          className="mt-1 w-full rounded-xl border border-ink/15 px-3 py-2.5"
                          min={1}
                          onChange={(event) => setProfileBudget(event.target.value)}
                          type="number"
                          value={profileBudget}
                        />
                      </label>
                      <button
                        className="self-end rounded-xl bg-leaf px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"
                        disabled={tokenBusy || !csrf}
                        type="submit"
                      >
                        {tokenBusy ? "Creating..." : "Create identity and token"}
                      </button>
                    </form>
                  )}

                  {createdMcpToken && (
                    <div className="mt-4 rounded-xl border border-amber-300 bg-amber-50 p-4">
                      <p className="text-sm font-semibold text-amber-950">
                        Copy this token now. It will not be shown again.
                      </p>
                      <code className="mt-2 block break-all rounded-lg bg-white p-3 text-xs">
                        {createdMcpToken.token}
                      </code>
                      <div className="mt-3 flex gap-2">
                        <button
                          className="rounded-lg bg-leaf px-3 py-2 text-sm font-semibold text-white"
                          onClick={() => void copyMcpToken()}
                          type="button"
                        >
                          Copy token
                        </button>
                        <button
                          className="rounded-lg border border-ink/15 px-3 py-2 text-sm"
                          onClick={() => setCreatedMcpToken(null)}
                          type="button"
                        >
                          Dismiss
                        </button>
                      </div>
                    </div>
                  )}

                  {tokenError && (
                    <p className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800">{tokenError}</p>
                  )}

                  {mcpTokens.length > 0 && (
                    <ul className="mt-4 divide-y divide-ink/10">
                      {mcpTokens.map((token) => (
                        <li className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm" key={token.id}>
                          <div>
                            <p className="font-medium">Created {new Date(token.created_at).toLocaleString()}</p>
                            <p className="text-ink/60">
                              {token.revoked_at
                                ? `Revoked ${new Date(token.revoked_at).toLocaleString()}`
                                : token.expires_at
                                  ? `Expires ${new Date(token.expires_at).toLocaleString()}`
                                  : "No expiry"}
                            </p>
                          </div>
                          {!token.revoked_at && (
                            <button
                              className="rounded-lg border border-red-900/20 px-3 py-2 text-red-800 disabled:opacity-50"
                              disabled={tokenBusy}
                              onClick={() => void revokeMcpToken(token.id)}
                              type="button"
                            >
                              Revoke
                            </button>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
                {account.linked && (
                  <section className="mt-8 overflow-hidden rounded-2xl border border-ink/10">
                    <div className="border-b border-ink/10 bg-white px-5 py-4">
                      <p className="text-sm font-semibold uppercase tracking-[0.16em] text-leaf">Food ordering assistant</p>
                      <p className="mt-1 text-sm text-ink/60">Recommendations use your linked dietary and allergen profile.</p>
                    </div>
                    <div aria-live="polite" className="max-h-80 space-y-3 overflow-y-auto bg-cream/70 p-4">
                      {chatMessages.length === 0 && (
                        <p className="rounded-xl bg-white p-4 text-sm leading-6 text-ink/65">
                          Ask for a restaurant or meal, or tell me what to add to your cart. I’ll show a fresh preview before you can confirm.
                        </p>
                      )}
                      {chatMessages.map((entry, index) => (
                        <div
                          className={`max-w-[92%] whitespace-pre-wrap rounded-2xl px-4 py-3 text-sm leading-6 ${entry.role === "user" ? "ml-auto bg-leaf text-white" : "bg-white text-ink"}`}
                          key={`${entry.role}-${index}`}
                        >
                          {entry.content}
                        </div>
                      ))}
                      {chatBusy && <p className="text-sm text-ink/50">Checking restaurants and menu...</p>}
                    </div>
                    <form className="flex gap-2 border-t border-ink/10 bg-white p-3" onSubmit={sendMessage}>
                      <input
                        aria-label="Message the ordering assistant"
                        className="min-w-0 flex-1 rounded-xl border border-ink/15 px-4 py-3 text-sm outline-none focus:border-leaf"
                        disabled={chatBusy || busy}
                        maxLength={2000}
                        onChange={(event) => setChatInput(event.target.value)}
                        placeholder="What would you like to eat?"
                        value={chatInput}
                      />
                      <button className="rounded-xl bg-leaf px-4 py-3 text-sm font-semibold text-white disabled:opacity-50" disabled={chatBusy || busy || !csrf || !chatInput.trim()}>
                        Send
                      </button>
                    </form>

                    {chatError && (
                      <p className="mx-4 my-3 rounded-xl bg-red-50 px-4 py-3 text-sm text-red-800">{chatError}</p>
                    )}
                    {toolResults.length > 0 && (
                      <div className="space-y-3 border-t border-ink/10 p-4">
                        <h3 className="text-sm font-semibold">Latest checked results</h3>
                        {toolResults.map((tool, index) => (
                          <article className="rounded-xl bg-cream p-4" key={`${tool.name}-${index}`}>
                            <p className="text-sm font-medium">{tool.summary}</p>
                            {tool.name === "search_restaurants" && Array.isArray(tool.data.restaurants) && (
                              <ul className="mt-3 space-y-2 text-sm">
                                {(tool.data.restaurants as { id: string; name: string; cuisine: string; city: string; is_open: boolean }[]).map((restaurant) => (
                                  <li className="rounded-lg bg-white px-3 py-2" key={restaurant.id}>
                                    <strong>{restaurant.name}</strong> · {restaurant.cuisine}, {restaurant.city}
                                    {!restaurant.is_open && <span className="text-red-700"> · Closed</span>}
                                  </li>
                                ))}
                              </ul>
                            )}
                            {tool.name === "get_menu" && Array.isArray(tool.data.dishes) && (
                              <ul className="mt-3 space-y-2 text-sm">
                                {(tool.data.dishes as {
                                  id: string;
                                  name: string;
                                  price: string;
                                  veg_type: string;
                                  jain_friendly: boolean;
                                  allergens: string[];
                                  allergen_metadata_complete: boolean;
                                  profile_eligible: boolean;
                                  profile_conflicts: string[];
                                }[]).map((dish) => (
                                  <li className="flex justify-between gap-3 rounded-lg bg-white px-3 py-2" key={dish.id}>
                                    <div>
                                      <p>
                                        {dish.name} · {dish.veg_type} ·{" "}
                                        {dish.jain_friendly ? "Jain-friendly" : "not Jain-friendly"}
                                      </p>
                                      <p className="text-ink/70">
                                        Allergens: {dish.allergen_metadata_complete
                                          ? (dish.allergens.length ? dish.allergens.join(", ") : "none listed")
                                          : `${dish.allergens.join(", ") || "unknown"} (metadata incomplete)`}
                                      </p>
                                      {!dish.profile_eligible && (
                                        <p className="text-red-700">
                                          Not suitable for your saved profile: {dish.profile_conflicts.join(" ")}
                                        </p>
                                      )}
                                    </div>
                                    <span className="shrink-0">INR {dish.price}</span>
                                  </li>
                                ))}
                              </ul>
                            )}
                          </article>
                        ))}
                      </div>
                    )}

                    {cart && (
                      <div className="border-t border-ink/10 p-4">
                        <h3 className="font-semibold">Current cart</h3>
                        {cart.is_empty ? (
                          <p className="mt-2 text-sm text-ink/60">Your cart is empty.</p>
                        ) : (
                          <ul className="mt-2 space-y-1 text-sm">
                            {cart.items.map((item, index) => (
                              <li className="flex justify-between gap-3" key={`${item.dish_id}-${index}`}>
                                <span>{formatCartItem(item)}{!item.is_eligible ? " · no longer eligible" : ""}</span>
                              </li>
                            ))}
                          </ul>
                        )}
                        <p className="mt-3 border-t border-ink/10 pt-3 text-right text-sm font-semibold">Subtotal: INR {formatCartMoney(cart.subtotal)}</p>
                      </div>
                    )}

                    {preview && (
                      <div className="border-t border-ink/10 bg-emerald-50/60 p-4">
                        <h3 className="font-semibold">Order preview — confirm before placing</h3>
                        <p className="mt-1 text-sm">{preview.restaurant.name} · {preview.restaurant.cuisine}, {preview.restaurant.city}</p>
                        <ul className="mt-3 space-y-1 text-sm">
                          {preview.items.map((item) => (
                            <li className="flex justify-between gap-3" key={item.dish_id}>
                              <span>{item.name} × {item.quantity}</span><span>INR {item.line_total}</span>
                            </li>
                          ))}
                        </ul>
                        <p className="mt-3 border-t border-emerald-900/10 pt-3 text-right font-semibold">Total: INR {preview.subtotal}</p>
                        {preview.requires_additional_confirmation && (
                          <p className="mt-2 text-sm text-amber-900">Over INR 2,000: after this confirmation, two separate actions on the website approval page are still required.</p>
                        )}
                        <button
                          className="mt-4 w-full rounded-xl bg-leaf px-4 py-3 text-sm font-semibold text-white disabled:opacity-50"
                          disabled={busy || chatBusy}
                          onClick={() => void confirmOrder()}
                          type="button"
                        >
                          {busy ? "Confirming..." : "Confirm this exact order"}
                        </button>
                      </div>
                    )}

                    {orderResult && (
                      <div className="border-t border-ink/10 p-4">
                        <p className="font-semibold">{orderResult.status === "placed" ? "Order placed" : "Approval needed"}</p>
                        <p className="mt-1 text-sm text-ink/65">{orderResult.message}</p>
                        {orderResult.order_id && <p className="mt-1 text-sm">Order ID: {orderResult.order_id}</p>}
                        {orderResult.approval_url && (
                          <a className="mt-3 inline-block rounded-xl bg-leaf px-4 py-2.5 text-sm font-semibold text-white" href={orderResult.approval_url}>
                            Review and approve order
                          </a>
                        )}
                      </div>
                    )}
                  </section>
                )}
                <button
                  className="mt-6 rounded-xl border border-ink/15 px-5 py-3 text-sm font-semibold transition hover:bg-cream disabled:opacity-50"
                  disabled={busy}
                  onClick={logout}
                  type="button"
                >
                  Sign out
                </button>
              </div>
            ) : (
              <>
                <div className="flex gap-2 rounded-xl bg-cream p-1.5">
                  {(["login", "register"] as const).map((choice) => (
                    <button
                      className={`flex-1 rounded-lg px-4 py-2.5 text-sm font-semibold transition ${mode === choice ? "bg-white text-ink shadow-sm" : "text-ink/55 hover:text-ink"}`}
                      key={choice}
                      onClick={() => { setMode(choice); setMessage(""); }}
                      type="button"
                    >
                      {choice === "login" ? "Sign in" : "Create account"}
                    </button>
                  ))}
                </div>
                <h2 className="mt-8 text-2xl font-semibold">
                  {mode === "login" ? "Welcome back" : "Start with an account"}
                </h2>
                <p className="mt-2 text-sm leading-6 text-ink/60">
                  {mode === "login" ? "Sign in to manage your connected identity." : "Your website account is created separately from your shopping profile."}
                </p>
                <form className="mt-7 space-y-5" onSubmit={submitAuth}>
                  <div>
                    <label className="mb-2 block text-sm font-medium" htmlFor="email">Email address</label>
                    <input
                      autoComplete="email"
                      className="w-full rounded-xl border border-ink/15 px-4 py-3 outline-none transition focus:border-leaf focus:ring-4 focus:ring-leaf/10"
                      id="email"
                      onChange={(event) => setEmail(event.target.value)}
                      required
                      type="email"
                      value={email}
                    />
                  </div>
                  <div>
                    <label className="mb-2 block text-sm font-medium" htmlFor="password">Password</label>
                    <input
                      autoComplete={mode === "login" ? "current-password" : "new-password"}
                      className="w-full rounded-xl border border-ink/15 px-4 py-3 outline-none transition focus:border-leaf focus:ring-4 focus:ring-leaf/10"
                      id="password"
                      minLength={mode === "register" ? 8 : undefined}
                      onChange={(event) => setPassword(event.target.value)}
                      required
                      type="password"
                      value={password}
                    />
                  </div>
                  <button className="w-full rounded-xl bg-leaf px-5 py-3.5 font-semibold text-white transition hover:bg-emerald-900 disabled:opacity-50" disabled={busy}>
                    {busy ? "Working…" : mode === "login" ? "Sign in" : "Create account"}
                  </button>
                </form>
              </>
            )}
            {message && (
              <p aria-live="polite" className="mt-5 rounded-xl bg-cream px-4 py-3 text-sm text-ink/75">
                {message}
              </p>
            )}
            <p className="mt-8 border-t border-ink/10 pt-5 text-xs leading-5 text-ink/45">
              We use secure, HttpOnly cookies for your session. Authentication tokens are never stored in browser storage.
            </p>
          </div>
        </section>
        <footer className="mt-14 text-center text-xs text-ink/40">Thoughtful food ordering, at your pace.</footer>
      </div>
    </main>
  );
}
