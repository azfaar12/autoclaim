import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";
import { checkEnv } from "./lib/env";

const PUBLIC = ["/login", "/auth", "/setup"];

/** Refreshes the Supabase session and redirects signed-out users away from protected routes. */
export async function proxy(req: NextRequest) {
  const { pathname } = req.nextUrl;
  if (!checkEnv().ok) return pathname === "/setup" ? NextResponse.next() : NextResponse.redirect(new URL("/setup", req.url));
  let res = NextResponse.next({ request: req });
  const supabase = createServerClient(process.env.NEXT_PUBLIC_SUPABASE_URL!, process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY!, {
    cookies: {
      getAll: () => req.cookies.getAll(),
      setAll: (list) => {
        list.forEach(({ name, value }) => req.cookies.set(name, value));
        res = NextResponse.next({ request: req });
        list.forEach(({ name, value, options }) => res.cookies.set(name, value, options));
      },
    },
  });
  const { data } = await supabase.auth.getUser();
  const isPublic = PUBLIC.some((p) => pathname.startsWith(p));
  if (!data.user && !isPublic) {
    if (pathname.startsWith("/api/")) return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
    return NextResponse.redirect(new URL("/login", req.url));
  }
  if (data.user && pathname === "/login" && !data.user.is_anonymous) return NextResponse.redirect(new URL("/", req.url));
  return res;
}
export const config = { matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"] };
