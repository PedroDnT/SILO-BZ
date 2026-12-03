import { Suspense } from "react";
import { StockPage } from "@/components/stock/StockPage";

export default function Page({ params }: PageProps<"/stock/[ticker]">) {
  return (
    <Suspense fallback={null}>
      <StockPage params={params} />
    </Suspense>
  );
}
