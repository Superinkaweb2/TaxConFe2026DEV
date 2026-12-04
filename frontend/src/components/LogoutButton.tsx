"use client";

import { useRouter } from "next/navigation";

import { clearToken } from "@/lib/auth";

type LogoutButtonProps = {
  className?: string;
};

export function LogoutButton({ className = "" }: LogoutButtonProps) {
  const router = useRouter();

  function cerrarSesion() {
    clearToken();
    router.replace("/login");
    router.refresh();
  }

  return (
    <button
      type="button"
      onClick={cerrarSesion}
      className={`rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-900 hover:bg-zinc-100 ${className}`.trim()}
    >
      Cerrar sesión
    </button>
  );
}
