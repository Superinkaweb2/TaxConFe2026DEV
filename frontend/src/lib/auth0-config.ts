export const AUTH0_DOMAIN = (process.env.NEXT_PUBLIC_AUTH0_DOMAIN ?? "")
  .trim()
  .replace(/^https?:\/\//, "")
  .replace(/\/$/, "");

export const AUTH0_CLIENT_ID = (
  process.env.NEXT_PUBLIC_AUTH0_CLIENT_ID ?? ""
).trim();

export const AUTH0_ENABLED = Boolean(AUTH0_DOMAIN && AUTH0_CLIENT_ID);

export const AUTH0_CALLBACK_PATH = "/auth0-callback";

export function auth0CallbackUrl(origin: string): string {
  return `${origin.replace(/\/$/, "")}${AUTH0_CALLBACK_PATH}`;
}
