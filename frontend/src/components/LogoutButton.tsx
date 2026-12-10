"use client";

import { useAuth0 } from "@auth0/auth0-react";
import { useRouter } from "next/navigation";

import { clearToken } from "@/lib/auth";
import { AUTH0_ENABLED } from "@/lib/auth0-config";

type LogoutButtonProps = {
  className?: string;
};

const BOTON_CLASS =
  "rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-900 hover:bg-zinc-100";

function LogoutButtonLocal({ className = "" }: LogoutButtonProps) {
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
      className={`${BOTON_CLASS} ${className}`.trim()}
    >
      Cerrar sesión
    </button>
  );
}

function LogoutButtonAuth0({ className = "" }: LogoutButtonProps) {
  const router = useRouter();
  const { logout } = useAuth0();

  async function cerrarSesion() {
    clearToken();
    try {
      await logout({
        logoutParams: { returnTo: window.location.origin },
      });
    } catch {
      router.replace("/login");
      router.refresh();
    }
  }

  return (
    <button
      type="button"
      onClick={() => void cerrarSesion()}
      className={`${BOTON_CLASS} ${className}`.trim()}
    >
      Cerrar sesión
    </button>
  );
}

export function LogoutButton(props: LogoutButtonProps) {
  return AUTH0_ENABLED ? (
    <LogoutButtonAuth0 {...props} />
  ) : (
    <LogoutButtonLocal {...props} />
  );
}
