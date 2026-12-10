"use client";

import { Auth0Provider } from "@auth0/auth0-react";
import type { ReactNode } from "react";

import {
  AUTH0_CLIENT_ID,
  AUTH0_DOMAIN,
  AUTH0_ENABLED,
} from "@/lib/auth0-config";

export function Auth0Shell({ children }: { children: ReactNode }) {
  if (!AUTH0_ENABLED) return children;

  return (
    <Auth0Provider
      domain={AUTH0_DOMAIN}
      clientId={AUTH0_CLIENT_ID}
      cacheLocation="memory"
      useRefreshTokens={false}
      authorizationParams={{ scope: "openid profile email" }}
    >
      {children}
    </Auth0Provider>
  );
}
