import { NextRequest, NextResponse } from "next/server";

const WIDGET_PROXY_TARGET = process.env.WIDGET_PROXY_TARGET ?? "http://localhost:8080";

function buildBackendUrl(): string {
  return `${WIDGET_PROXY_TARGET.replace(/\/$/, "")}/public/widget/chat`;
}

export async function GET(request: NextRequest): Promise<NextResponse> {
  const target = new URL("/widget-test.html", request.url);
  target.searchParams.set("open", "1");
  return NextResponse.redirect(target);
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  const body = await request.text();
  const backendResponse = await fetch(buildBackendUrl(), {
    method: "POST",
    headers: {
      "Content-Type": request.headers.get("content-type") ?? "application/json",
    },
    body,
    cache: "no-store",
  });

  const responseText = await backendResponse.text();
  return new NextResponse(responseText, {
    status: backendResponse.status,
    headers: {
      "Content-Type": backendResponse.headers.get("content-type") ?? "application/json",
    },
  });
}
