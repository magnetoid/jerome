import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import { detailOf } from "@/lib/jobs";
import { invalidateGlossary, KIND_LABELS, type GlossaryTerm, type TermKind } from "@/lib/glossary";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NATIVE_SELECT } from "@/components/NativeSelect";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";

const KINDS = Object.keys(KIND_LABELS) as TermKind[];

function KindSelect({ value, onChange, label, id }: { value: TermKind; onChange: (k: TermKind) => void; label: string; id?: string }) {
  return (
    <select id={id} aria-label={id ? undefined : label} className={NATIVE_SELECT} value={value} onChange={(e) => onChange(e.target.value as TermKind)}>
      {KINDS.map((k) => <option key={k} value={k}>{KIND_LABELS[k]}</option>)}
    </select>
  );
}

function AddForm({ bookId, onClose }: { bookId: string; onClose: () => void }) {
  const client = useQueryClient();
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const [note, setNote] = useState("");
  const [kind, setKind] = useState<TermKind>("term");
  const add = useMutation({
    mutationFn: () =>
      apiFetch(`/v1/books/${bookId}/glossary/terms`, {
        method: "POST",
        json: { source: source.trim(), target: target.trim(), note: note.trim() || null, kind },
      }),
    onSuccess: () => { setSource(""); setTarget(""); setNote(""); setKind("term"); },
    onSettled: () => invalidateGlossary(client, bookId),
  });
  const submit = (e: FormEvent) => { e.preventDefault(); add.mutate(); };

  return (
    <form onSubmit={submit} className="space-y-3" aria-label="Add term">
      <h3 className="font-display text-lg">Add a term</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="glossary-source">Source</Label>
          <Input id="glossary-source" autoFocus value={source} onChange={(e) => setSource(e.target.value)} maxLength={200} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="glossary-target">Translation</Label>
          <Input id="glossary-target" value={target} onChange={(e) => setTarget(e.target.value)} maxLength={200} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="glossary-note">Note (optional)</Label>
          <Input id="glossary-note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="glossary-kind">Kind</Label>
          <KindSelect id="glossary-kind" label="Kind" value={kind} onChange={setKind} />
        </div>
      </div>
      {add.isError && <p role="alert" className="text-sm text-destructive">{detailOf(add.error)}</p>}
      <div className="flex gap-2">
        <Button type="submit" disabled={add.isPending || !source.trim() || !target.trim()}>Add term</Button>
        <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
      </div>
    </form>
  );
}

function TermRow({ term, bookId, onDelete }: { term: GlossaryTerm; bookId: string; onDelete: (t: GlossaryTerm) => void }) {
  const client = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [source, setSource] = useState(term.source);
  const [target, setTarget] = useState(term.target);
  const [note, setNote] = useState(term.note ?? "");
  const [kind, setKind] = useState<TermKind>(term.kind);
  const save = useMutation({
    mutationFn: () => {
      // Only what changed; a cleared note is sent as null.
      const body: Record<string, unknown> = {};
      if (source.trim() !== term.source) body.source = source.trim();
      if (target.trim() !== term.target) body.target = target.trim();
      if (note.trim() !== (term.note ?? "")) body.note = note.trim() || null;
      if (kind !== term.kind) body.kind = kind;
      return Object.keys(body).length === 0
        ? Promise.resolve(null)
        : apiFetch(`/v1/glossary-terms/${term.id}`, { method: "PATCH", json: body });
    },
    onSuccess: () => setEditing(false),
    onSettled: () => invalidateGlossary(client, bookId),
  });
  const edit = () => {
    setSource(term.source); setTarget(term.target); setNote(term.note ?? ""); setKind(term.kind);
    save.reset();
    setEditing(true);
  };

  if (editing) {
    return (
      <TableRow>
        <TableCell colSpan={5} className="whitespace-normal">
          <form
            className="space-y-2"
            onSubmit={(e) => { e.preventDefault(); save.mutate(); }}
          >
            <div className="grid gap-2 sm:grid-cols-4">
              <Input aria-label={`Source of ${term.source}`} value={source} maxLength={200} onChange={(e) => setSource(e.target.value)} />
              <Input aria-label={`Translation of ${term.source}`} value={target} maxLength={200} onChange={(e) => setTarget(e.target.value)} />
              <Input aria-label={`Note on ${term.source}`} value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
              <KindSelect label={`Kind of ${term.source}`} value={kind} onChange={setKind} />
            </div>
            {save.isError && <p role="alert" className="text-sm text-destructive">{detailOf(save.error)}</p>}
            <div className="flex gap-2">
              <Button type="submit" size="sm" aria-label={`Save ${term.source}`} disabled={save.isPending || !source.trim() || !target.trim()}>Save</Button>
              <Button type="button" size="sm" variant="ghost" aria-label={`Cancel editing ${term.source}`} onClick={() => setEditing(false)}>Cancel</Button>
            </div>
          </form>
        </TableCell>
      </TableRow>
    );
  }
  return (
    <TableRow>
      <TableCell className="whitespace-normal">
        <span className="font-display text-base">{term.source}</span>
        <div className="text-xs text-muted-foreground">{KIND_LABELS[term.kind] ?? term.kind}</div>
      </TableCell>
      <TableCell className="whitespace-normal font-display text-base">{term.target}</TableCell>
      <TableCell className="whitespace-normal text-muted-foreground">{term.note}</TableCell>
      <TableCell className="text-muted-foreground">Used {term.occurrences}×</TableCell>
      <TableCell className="text-right">
        <Button size="sm" variant="ghost" aria-label={`Edit ${term.source}`} onClick={edit}>Edit</Button>
        <Button size="sm" variant="ghost" aria-label={`Delete ${term.source}`} onClick={() => onDelete(term)}>Delete</Button>
      </TableCell>
    </TableRow>
  );
}

/** The terms in use (active), with adding, editing in place and deleting. */
export default function Terms({
  bookId, terms, adding, onCloseAdd,
}: { bookId: string; terms: GlossaryTerm[]; adding: boolean; onCloseAdd: () => void }) {
  const client = useQueryClient();
  const [deleting, setDeleting] = useState<GlossaryTerm | null>(null);
  const remove = useMutation({
    mutationFn: (id: number) => apiFetch(`/v1/glossary-terms/${id}`, { method: "DELETE" }),
    onSettled: () => invalidateGlossary(client, bookId),
  });

  return (
    <section className="space-y-4" aria-labelledby="h-terms">
      <h2 id="h-terms" className="font-display text-xl">Terms</h2>
      {adding && <AddForm bookId={bookId} onClose={onCloseAdd} />}
      {terms.length > 0 && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Source</TableHead>
              <TableHead>Translation</TableHead>
              <TableHead>Note</TableHead>
              <TableHead>In the book</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {terms.map((t) => <TermRow key={t.id} term={t} bookId={bookId} onDelete={setDeleting} />)}
          </TableBody>
        </Table>
      )}

      <AlertDialog open={deleting !== null} onOpenChange={(o) => { if (!o) { setDeleting(null); remove.reset(); } }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete “{deleting?.source}”?</AlertDialogTitle>
            <AlertDialogDescription>
              The translation will no longer be told to use “{deleting?.target}”. Paragraphs already translated stay as they are.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {remove.isError && <p role="alert" className="text-sm text-destructive">{detailOf(remove.error)}</p>}
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={remove.isPending}
              onClick={(e) => {
                e.preventDefault();
                if (deleting) remove.mutate(deleting.id, { onSuccess: () => setDeleting(null) });
              }}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
