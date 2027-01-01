"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Eye, EyeOff } from "lucide-react";
import { apiFetch, saveAuthSession } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

export default function LoginPage() {
  const router = useRouter();
  const { toast } = useToast();

  const [mode, setMode] = useState("login"); // "login" | "register"
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [hospitalName, setHospitalName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      const path = mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const payload =
        mode === "login"
          ? { email, password }
          : { email, password, full_name: fullName, phone, hospital_name: hospitalName };
      const data = await apiFetch(path, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      saveAuthSession(data.token, data.user);
      toast(
        mode === "login" ? "Signed in." : "Account created. Set up your first voice agent next.",
        "success",
      );
      router.replace(mode === "login" ? "/" : "/onboarding");
    } catch (err) {
      setError(err.message || "Could not sign in.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#F6F8F9] px-4 py-12">
      <div className="w-full max-w-[420px]">
        <div className="sheet p-6 sm:p-7">
          {/* Flat underline tab bar */}
          <div className="mb-6 flex gap-6 border-b border-[#DCE3E8]">
            {[
              ["login", "Sign in"],
              ["register", "Create account"],
            ].map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => {
                  setMode(key);
                  setError("");
                }}
                className={`-mb-px border-b-2 pb-2.5 text-sm font-medium transition-colors ${
                  mode === key
                    ? "border-[#0F6E6E] text-[#0F6E6E]"
                    : "border-transparent text-[#566573] hover:text-[#18222B]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          <h1 className="text-xl font-semibold text-[#18222B]">
            {mode === "login" ? "Sign in to your workspace" : "Register your business"}
          </h1>
          <p className="mt-1 text-sm text-[#566573]">
            {mode === "login"
              ? "Manage your voice agents, bookings, knowledge, and calls."
              : "Create an account to launch your first AI voice agent."}
          </p>

          {error && (
            <div className="mt-4 rounded border border-[#E6C5C5] bg-[#FDF5F5] px-3 py-2 text-xs text-[#A82A2A]">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-5 space-y-4">
            {mode === "register" && (
              <>
                <div>
                  <label className="mb-1 block text-xs font-medium text-[#18222B]">
                    Business name
                  </label>
                  <input
                    className="input-field"
                    placeholder="Your business name"
                    value={hospitalName}
                    onChange={(e) => setHospitalName(e.target.value)}
                    required
                  />
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[#18222B]">
                      Your name
                    </label>
                    <input
                      className="input-field"
                      placeholder="Full name"
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[#18222B]">
                      Phone number
                    </label>
                    <input
                      className="input-field font-mono"
                      placeholder="9876543210"
                      value={phone}
                      onChange={(e) => setPhone(e.target.value)}
                      required
                    />
                  </div>
                </div>
              </>
            )}

            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Email address
              </label>
              <input
                type="email"
                autoComplete="email"
                className="input-field"
                placeholder="you@business.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Password
              </label>
              <div className="relative flex items-center">
                <input
                  type={showPassword ? "text" : "password"}
                  autoComplete={mode === "login" ? "current-password" : "new-password"}
                  className="input-field pr-10"
                  placeholder={mode === "register" ? "At least 6 characters" : "Enter password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  minLength={6}
                  required
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  className="absolute right-2.5 p-1 text-[#566573] hover:text-[#18222B]"
                  aria-label={showPassword ? "Hide password" : "Show password"}
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>

            <button type="submit" disabled={submitting} className="btn-primary w-full py-2.5">
              {submitting
                ? mode === "login"
                  ? "Signing in…"
                  : "Creating account…"
                : mode === "login"
                  ? "Sign in"
                  : "Create account"}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
