"use client";

import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useEffect } from "react";

export default function AgentEntryPage() {
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();

  useEffect(() => {
    const companyId = searchParams.get("company_id");
    const suffix = companyId ? `?company_id=${encodeURIComponent(companyId)}` : "";
    router.replace(`/agents/${params.id}/metrics${suffix}`);
  }, [params.id, router, searchParams]);

  return null;
}
