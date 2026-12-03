import { Suspense } from "react";
import { RatesPage } from "@/components/rates/RatesPage";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <RatesPage />
    </Suspense>
  );
}
