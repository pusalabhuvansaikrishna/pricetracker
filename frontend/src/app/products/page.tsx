"use client";

import { PackageSearch, Search } from "lucide-react";
import { useState } from "react";
import { AddProduct } from "@/components/add-product";
import { BulkAdd } from "@/components/bulk-add";
import { ProductTable, type SortKey } from "@/components/product-table";
import { Card, EmptyState, ErrorNote, Segmented, Skeleton } from "@/components/ui";
import type { Product } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export default function ProductsPage() {
  const [sort, setSort] = useState<SortKey>("created");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [marketplace, setMarketplace] = useState<"" | "amazon_in" | "myntra" | "flipkart" | "decathlon_in" | "web">("");
  const [status, setStatus] = useState<"" | "active" | "paused" | "stopped">("");
  const [q, setQ] = useState("");

  const params = new URLSearchParams({ sort, order });
  if (marketplace) params.set("marketplace", marketplace);
  if (status) params.set("status", status);
  if (q.trim()) params.set("q", q.trim());
  const { data, error, loading, reload } = useApi<Product[]>(`/products?${params}`, 20000);

  function onSort(k: SortKey) {
    if (k === sort) setOrder(order === "asc" ? "desc" : "asc");
    else { setSort(k); setOrder(k === "title" || k === "price" || k === "change" ? "asc" : "desc"); }
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Products</h1>
        <p className="mt-1 text-sm text-ink-3">Every tracked product with its lowest eligible price and monitoring state.</p>
      </div>
      <AddProduct />
      <BulkAdd onAdded={() => void reload()} />
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-3" aria-hidden />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search title, brand or ID" aria-label="Search products"
            className="h-8 w-64 rounded-lg border border-line bg-surface-2 pl-8 pr-3 text-sm placeholder:text-ink-3 focus:border-[#338ced] focus:outline-none" />
        </div>
        <Segmented label="Marketplace" value={marketplace} onChange={setMarketplace}
          options={[{ value: "", label: "All" }, { value: "amazon_in", label: "Amazon" }, { value: "myntra", label: "Myntra" }, { value: "flipkart", label: "Flipkart" }, { value: "decathlon_in", label: "Decathlon" }, { value: "web", label: "Other" }]} />
        <Segmented label="Monitoring status" value={status} onChange={setStatus}
          options={[{ value: "", label: "Any status" }, { value: "active", label: "Active" }, { value: "paused", label: "Paused" }, { value: "stopped", label: "Stopped" }]} />
      </div>
      {error && <ErrorNote>{error.message}</ErrorNote>}
      <Card>
        {loading && !data ? (
          <div className="space-y-2 p-5">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-12" />)}</div>
        ) : data && data.length ? (
          <ProductTable products={data} onChanged={reload} sort={sort} order={order} onSort={onSort} />
        ) : (
          <EmptyState icon={<PackageSearch className="size-6" />} title="No products match">
            {q || marketplace || status ? "Try clearing the filters." : "Paste a product URL above to start tracking."}
          </EmptyState>
        )}
      </Card>
    </div>
  );
}
