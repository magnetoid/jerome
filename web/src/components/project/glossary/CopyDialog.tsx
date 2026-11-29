import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { apiFetch } from "@/lib/api";
import { detailOf } from "@/lib/jobs";
import { invalidateGlossary } from "@/lib/glossary";
import { useProjects, type Project } from "@/hooks/useProjects";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { NATIVE_SELECT } from "@/components/NativeSelect";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog";

const language = (variant: string | null | undefined) => (variant ?? "").slice(0, 2).toLowerCase();

/** Copy the active terms of another translation of the same language pair into this book. */
export default function CopyDialog({ project }: { project: Project }) {
  const bookId = String(project.id);
  const client = useQueryClient();
  const projects = useProjects();
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState("");
  const pair = `${language(project.source_variant)}>${language(project.variant)}`;
  const candidates = (projects.data ?? []).filter(
    (p) =>
      p.work === "translate" &&
      String(p.id) !== bookId &&
      `${language(p.source_variant)}>${language(p.variant)}` === pair,
  );
  const copy = useMutation({
    mutationFn: () =>
      apiFetch<{ added: number; skipped: number }>(`/v1/books/${bookId}/glossary/copy`, {
        method: "POST",
        json: { from_book_id: Number(from) },
      }),
    onSuccess: (r) => {
      toast.success(`Added ${r.added}, skipped ${r.skipped} already here`);
      setOpen(false);
    },
    onSettled: () => invalidateGlossary(client, bookId),
  });

  return (
    <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) { setFrom(""); copy.reset(); } }}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">Copy from another book</Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Copy from another book</DialogTitle>
          <DialogDescription>
            Adds that book's glossary terms to this one. Terms already here are kept as they are.
          </DialogDescription>
        </DialogHeader>
        {candidates.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No other translation project has the same pair of languages.
          </p>
        ) : (
          <div className="space-y-2">
            <Label htmlFor="glossary-copy-from">Book to copy from</Label>
            <select
              id="glossary-copy-from"
              className={NATIVE_SELECT}
              value={from}
              onChange={(e) => setFrom(e.target.value)}
            >
              <option value="" hidden>Choose a book</option>
              {candidates.map((p) => <option key={p.id} value={String(p.id)}>{p.title}</option>)}
            </select>
          </div>
        )}
        {copy.isError && <p role="alert" className="text-sm text-destructive">{detailOf(copy.error)}</p>}
        <DialogFooter>
          <Button disabled={!from || copy.isPending} onClick={() => copy.mutate()}>Copy terms</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
