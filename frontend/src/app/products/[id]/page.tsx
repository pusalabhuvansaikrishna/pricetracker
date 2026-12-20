import { Suspense } from "react";
import { ProductDetail } from "@/components/product-detail";
import { Skeleton } from "@/components/ui";

export default function ProductPage() {
  return (
    <Suspense fallback={<div className="space-y-4"><Skeleton className="h-28" /><Skeleton className="h-24" /><Skeleton className="h-80" /></div>}>
      <ProductDetail />
    </Suspense>
  );
}
