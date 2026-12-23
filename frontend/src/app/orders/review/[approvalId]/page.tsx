"use client";

import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

type OrderItem = {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: string;
  line_total: string;
};

type Approval = {
  approval_id: string;
  status: "pending_review" | "reviewed" | "approved" | "expired";
  expires_at: string;
  restaurant: { id: string; name: string; city: string; cuisine: string };
  items: OrderItem[];
  subtotal: string;
  order_id: string | null;
};

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    credentials: "include",
    headers,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof payload.detail === "string" ? payload.detail : "Request failed.");
  }
  return payload as T;
}

export default function OrderReviewPage() {
  const params = useParams<{ approvalId: string }>();
  const approvalId = params.approvalId;
  const [approval, setApproval] = useState<Approval | null>(null);
  const [csrf, setCsrf] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const loadApproval = useCallback(async () => {
    try {
      const token = await api<{ csrf_token: string }>("/api/auth/csrf");
      setCsrf(token.csrf_token);
      const current = await api<Approval>(`/api/orders/approvals/${encodeURIComponent(approvalId)}`);
      setApproval(current);
      setMessage("");
    } catch (error) {
      setApproval(null);
      setMessage(error instanceof Error ? error.message : "Could not load this approval.");
    }
  }, [approvalId]);

  useEffect(() => {
    void loadApproval();
  }, [loadApproval]);

  async function submitAction(action: "review" | "approve") {
    if (action === "approve" && !window.confirm(
      "This is the final approval action. It will place the order using the displayed items and total."
    )) {
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const result = await api<{ status: string; order_id: string | null }>(
        `/api/orders/approvals/${encodeURIComponent(approvalId)}/${action}`,
        { method: "POST", headers: { "X-CSRF-Token": csrf } },
      );
      await loadApproval();
      if (action === "approve" && result.order_id) {
        setMessage(`Order placed. Order ID: ${result.order_id}`);
      } else if (action === "review") {
        setMessage("Review recorded. Confirm below to place this order.");
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not complete the approval action.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="min-h-screen px-5 py-10 sm:px-8 sm:py-16">
      <section className="mx-auto max-w-2xl rounded-[2rem] border border-white bg-white p-6 shadow-card sm:p-9">
        <a className="text-sm font-semibold text-leaf hover:underline" href="/">Twiggy Genie</a>
        <p className="mt-8 text-sm font-semibold uppercase tracking-[0.18em] text-leaf">Order approval</p>
        <h1 className="mt-3 text-3xl font-semibold tracking-tight">Review this order</h1>
        <p className="mt-3 text-sm leading-6 text-ink/60">
          Orders above INR 2,000 require two deliberate website actions. This page will not place an order just by being opened.
        </p>

        {approval ? (
          <>
            <div className="mt-6 rounded-2xl bg-cream p-5">
              <h2 className="text-lg font-semibold">{approval.restaurant.name}</h2>
              <p className="mt-1 text-sm text-ink/60">{approval.restaurant.cuisine} · {approval.restaurant.city}</p>
              <ul className="mt-5 divide-y divide-ink/10">
                {approval.items.map((item) => (
                  <li className="flex justify-between gap-4 py-3 text-sm" key={item.dish_id}>
                    <span>{item.name} × {item.quantity}</span>
                    <span className="shrink-0">INR {item.line_total}</span>
                  </li>
                ))}
              </ul>
              <div className="mt-3 flex justify-between border-t border-ink/15 pt-4 font-semibold">
                <span>Subtotal</span><span>INR {approval.subtotal}</span>
              </div>
            </div>
            <p className="mt-4 text-sm text-ink/60">
              Approval expires {new Date(approval.expires_at).toLocaleString()}.
            </p>
            {approval.status === "pending_review" && (
              <button
                className="mt-6 w-full rounded-xl bg-leaf px-5 py-3 font-semibold text-white transition hover:bg-emerald-900 disabled:opacity-50"
                disabled={busy || !csrf}
                onClick={() => void submitAction("review")}
                type="button"
              >
                {busy ? "Working..." : "I have reviewed this order"}
              </button>
            )}
            {approval.status === "reviewed" && (
              <button
                className="mt-6 w-full rounded-xl bg-leaf px-5 py-3 font-semibold text-white transition hover:bg-emerald-900 disabled:opacity-50"
                disabled={busy || !csrf}
                onClick={() => void submitAction("approve")}
                type="button"
              >
                {busy ? "Working..." : "Approve and place order"}
              </button>
            )}
            {approval.status === "approved" && (
              <p className="mt-6 rounded-xl bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-900">
                This order has been placed{approval.order_id ? ` (ID: ${approval.order_id})` : ""}.
              </p>
            )}
            {approval.status === "expired" && (
              <p className="mt-6 rounded-xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
                This approval has expired. Request a fresh order preview.
              </p>
            )}
          </>
        ) : (
          <div className="mt-6 rounded-xl bg-cream px-4 py-3 text-sm leading-6 text-ink/70">
            {message || "Loading order details..."}
            <p className="mt-2">Sign in to the linked website account, then reopen this review link.</p>
          </div>
        )}

        {message && approval && (
          <p aria-live="polite" className="mt-5 rounded-xl bg-cream px-4 py-3 text-sm text-ink/75">
            {message}
          </p>
        )}
        <p className="mt-8 border-t border-ink/10 pt-5 text-xs leading-5 text-ink/45">
          This page never approves an order automatically. Review and final approval are separate actions.
        </p>
      </section>
    </main>
  );
}
