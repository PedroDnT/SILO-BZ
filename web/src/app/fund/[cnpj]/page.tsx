import { Suspense } from "react";
import { FundPage } from "@/components/fund/FundPage";

export default function Page({ params }: PageProps<"/fund/[cnpj]">) {
  return (
    <Suspense fallback={null}>
      <FundPage params={params} />
    </Suspense>
  );
}
