"use client";

import React, { useState } from "react";
import { loginWithCredentials, registerAccount, fetchCurrentUser } from "@/lib/api";
import { AuthUserData } from "@/lib/types";
import { Lock, LogIn, UserPlus, X, AlertCircle } from "lucide-react";

interface AuthModalProps {
  isOpen: boolean;
  onClose: () => void;
  onAuthenticated: (token: string, user: AuthUserData) => void;
}

export function AuthModal({ isOpen, onClose, onAuthenticated }: AuthModalProps) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setIsSubmitting(true);

    try {
      if (mode === "register") {
        await registerAccount(email.trim(), password);
      }
      const tokenRes = await loginWithCredentials(email.trim(), password);
      if (typeof window !== "undefined") {
        window.localStorage.setItem("auth_token", tokenRes.access_token);
      }
      const user = await fetchCurrentUser(tokenRes.access_token);
      setPassword("");
      onAuthenticated(tokenRes.access_token, user);
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-xs p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-modal-title"
    >
      <div className="w-full max-w-md rounded-lg bg-surface border border-surfaceBorder shadow-2xl overflow-hidden text-xs font-sans">
        <div className="flex items-center justify-between px-4 py-3 border-b border-surfaceBorder bg-background/60">
          <div className="flex items-center gap-2">
            <Lock className="w-4 h-4 text-gold" />
            <h2 id="auth-modal-title" className="text-sm font-bold text-slate-100 uppercase tracking-wide">
              {mode === "login" ? "Platform Sign In" : "Create Paper Research Account"}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-slate-200 p-1 rounded"
            aria-label="Close authentication modal"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex border-b border-surfaceBorder bg-background/40 font-mono text-[11px]">
          <button
            type="button"
            onClick={() => {
              setMode("login");
              setErrorMsg(null);
            }}
            className={`flex-1 py-2 font-semibold transition-colors ${
              mode === "login"
                ? "text-gold border-b-2 border-gold bg-surface"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Sign In
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("register");
              setErrorMsg(null);
            }}
            className={`flex-1 py-2 font-semibold transition-colors ${
              mode === "register"
                ? "text-cyanAccent border-b-2 border-cyanAccent bg-surface"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Register Trader
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-4 space-y-3">
          {errorMsg && (
            <div
              role="alert"
              className="flex items-start gap-2 p-2.5 rounded bg-red-950/40 border border-red-800/50 text-red-300 text-[11px]"
            >
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          <div className="space-y-1">
            <label htmlFor="auth-email" className="block text-[11px] font-medium text-slate-300">
              Email Address
            </label>
            <input
              id="auth-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="analyst@quant.local"
              className="w-full rounded bg-background border border-surfaceBorder px-3 py-2 text-slate-100 text-xs focus:outline-none focus:border-gold"
            />
          </div>

          <div className="space-y-1">
            <label htmlFor="auth-password" className="block text-[11px] font-medium text-slate-300">
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              required
              minLength={8}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Minimum 8 characters"
              className="w-full rounded bg-background border border-surfaceBorder px-3 py-2 text-slate-100 text-xs focus:outline-none focus:border-gold"
            />
          </div>

          <div className="text-[10px] text-slate-400 bg-background/60 border border-surfaceBorder rounded p-2 font-mono">
            Mode locked to <strong>PAPER_ONLY</strong>. Authenticates against <code>/api/v1/auth</code> and unlocks
            drawing sync, risk previews, paper execution &amp; experiment mutations.
          </div>

          <button
            type="submit"
            disabled={isSubmitting}
            className="w-full py-2 px-3 rounded bg-gold text-black font-semibold text-xs hover:bg-gold-light disabled:opacity-50 flex items-center justify-center gap-1.5 transition-colors"
          >
            {mode === "login" ? <LogIn className="w-3.5 h-3.5" /> : <UserPlus className="w-3.5 h-3.5" />}
            <span>
              {isSubmitting
                ? "Authenticating..."
                : mode === "login"
                ? "Sign In to Workspace"
                : "Create Account & Sign In"}
            </span>
          </button>
        </form>
      </div>
    </div>
  );
}
