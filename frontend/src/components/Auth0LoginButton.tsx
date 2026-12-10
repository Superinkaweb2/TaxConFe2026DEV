"use client";

import { useAuth0 } from "@auth0/auth0-react";

import { auth0CallbackUrl } from "@/lib/auth0-config";

export function Auth0LoginButton({
  onError,
}: {
  onError: (message: string) => void;
}) {
  const { loginWithRedirect } = useAuth0();

  async function iniciarSesionAuth0() {
    try {
      await loginWithRedirect({
        authorizationParams: {
          redirect_uri: auth0CallbackUrl(window.location.origin),
          scope: "openid profile email",
        },
      });
    } catch {
      onError("No se pudo iniciar sesión con Auth0.");
    }
  }

  return (
    <button
      type="button"
      onClick={() => void iniciarSesionAuth0()}
      className="w-full rounded-lg border border-zinc-300 bg-white px-4 py-2.5 font-medium text-zinc-950 transition hover:bg-zinc-50"
    >
      Continuar con Auth0
    </button>
  );
}
