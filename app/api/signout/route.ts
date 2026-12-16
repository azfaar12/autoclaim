import { NextResponse } from "next/server";
import { serverClient } from "@/lib/supabase/server";

export async function POST(req: Request) {
  const db = await serverClient();
  await db.auth.signOut();
  return NextResponse.redirect(new URL("/login", req.url), 303);
}
