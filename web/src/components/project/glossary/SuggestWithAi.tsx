import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { apiFetch } from "@/lib/api";
import { detailOf, jobNoun, jobsKey, latestGlossaryJob, type Job } from "@/lib/jobs";
import { invalidateGlossary } from "@/lib/glossary";
import { money } from "@/lib/format";
import { PROJECTS_KEY, isProgressing, type Project } from "@/hooks/useProjects";
import { useBookJobs } from "@/hooks/useBookJobs";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog";
import AttentionPanel from "@/components/project/AttentionPanel";
import CancelJob from "@/components/project/CancelJob";

interface Estimate {
  chunks: number;
  total: { low: string; high: string };
}

/** Lets the AI read the source book and propose glossary terms, after a cost limit is set. */
export function SuggestWithAi({ project }: { project: Project }) {
  const bookId = String(project.id);
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [limit, setLimit] = useState<string | null>(null);

  const estimate = useQuery({
    queryKey: ["estimate", bookId, "glossary"],
    queryFn: () =>
      apiFetch<Estimate>(`/v1/books/${bookId}/estimate`, { method: "POST", json: { type: "glossary" } }),
    enabled: open,
  });
  const suggested = estimate.data ? String(Math.max(1, Math.ceil(Number(estimate.data.total.high)))) : "";
  const shown = limit ?? suggested;
  const maxCost = Number(shown);
  // Never a paid run without the estimate on screen and a limit the owner has seen.
  const limitValid = estimate.isSuccess && shown.trim() !== "" && Number.isFinite(maxCost) && maxCost > 0;

  const start = useMutation({
    mutationFn: () =>
      apiFetch<Job>(`/v1/books/${bookId}/jobs`, { method: "POST", json: { type: "glossary", max_cost: maxCost } }),
    onSuccess: () => {
      toast.success("Suggesting glossary terms. They appear here as suggestions to accept.");
      setOpen(false);
      void client.invalidateQueries({ queryKey: PROJECTS_KEY });
      void client.invalidateQueries({ queryKey: jobsKey(bookId) });
    },
  });

  const error = estimate.isError ? detailOf(estimate.error) : start.isError ? detailOf(start.error) : null;

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) { setLimit(null); start.reset(); }
      }}
    >
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" disabled={project.active_job !== null}>Suggest with AI</Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Suggest terms with AI</DialogTitle>
          <DialogDescription>
            The AI reads the source book and proposes names and terms with a translation for each. Nothing is used in
            the translation until you accept it.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (limitValid && !start.isPending) start.mutate();
          }}
        >
          <p className="text-sm" aria-live="polite">
            {estimate.data
              ? `Estimated cost: ${money(estimate.data.total.low)} to ${money(estimate.data.total.high)}`
              : estimate.isError ? "" : "Estimating cost…"}
          </p>
          <div className="max-w-xs space-y-2">
            <Label htmlFor="glossary-cost-limit">Cost limit (dollars)</Label>
            <Input
              id="glossary-cost-limit"
              type="number"
              min="0"
              step="any"
              inputMode="decimal"
              value={shown}
              onChange={(e) => setLimit(e.target.value)}
            />
            <p className="text-sm text-muted-foreground">The suggestions pause if they reach this.</p>
          </div>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <DialogFooter>
            <Button type="submit" disabled={!limitValid || start.isPending}>
              {start.isPending ? "Starting…" : "Start"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** The passages a finished proposal could not use (unusable or refused replies), in words; null for none. */
function unreadPassages(job: Job): string | null {
  const n = (job.stats.unusable ?? 0) + (job.stats.refusals ?? 0);
  if (n <= 0) return null;
  return n === 1
    ? "1 passage could not be read by the AI, so its terms are missing."
    : `${n} passages could not be read by the AI, so their terms are missing.`;
}

/**
 * Where the glossary proposal stands: a progress line while it runs, the attention panel when it
 * paused or last failed, and on the tab a Cancel for a queued, running or paused one (a proposal
 * whose worker died stays running and holds the book). After a finished proposal it says how
 * many passages the AI could not read. With `onOpenGlossary` (the Overview) it shows only a
 * running or paused proposal, with a link to the tab.
 */
export function GlossaryJobStatus({ project, onOpenGlossary }: { project: Project; onOpenGlossary?: () => void }) {
  const bookId = String(project.id);
  const client = useQueryClient();
  const jobs = useBookJobs(bookId, project.active_job);
  const active = project.active_job?.type === "glossary" ? project.active_job : null;

  if (active) {
    const pct = active.chapters_total > 0 ? (active.chapters_done / active.chapters_total) * 100 : 0;
    const link = onOpenGlossary && (
      <Button variant="link" size="sm" className="h-auto p-0" onClick={onOpenGlossary}>Open the glossary</Button>
    );
    const cancel = !onOpenGlossary && (
      <CancelJob
        bookId={bookId}
        jobId={active.id}
        noun={jobNoun(active).toLowerCase()}
        onCancelled={() => void invalidateGlossary(client, bookId)}
      />
    );
    if (isProgressing(project)) {
      return (
        <div className="space-y-2">
          <div className="flex items-center gap-3">
            <Progress value={pct} running aria-label="Suggesting glossary terms" />
            <span className="text-sm whitespace-nowrap text-muted-foreground">
              {active.chapters_done} of {active.chapters_total}
            </span>
          </div>
          <p className="flex flex-wrap items-center gap-x-4 text-sm text-muted-foreground">
            <span>Suggesting glossary terms · {money(active.cost_actual)} of {money(active.max_cost)}</span>
            {link}
          </p>
          {cancel}
        </div>
      );
    }
    if (onOpenGlossary) {
      return (
        <p className="flex flex-wrap items-center gap-x-4 text-sm">
          <span>Glossary suggestions paused at their cost limit.</span>
          {link}
        </p>
      );
    }
    const job = jobs.data?.find((j) => String(j.id) === String(active.id));
    return (
      <div className="space-y-4">
        {job && <AttentionPanel bookId={bookId} activeJobId={null} job={job} />}
        {cancel}
      </div>
    );
  }

  const last = latestGlossaryJob(jobs.data);
  if (onOpenGlossary || !last) return null;
  if (last.status === "completed") {
    const unread = unreadPassages(last);
    return unread ? <p className="text-sm text-amber-900 dark:text-amber-200">{unread}</p> : null;
  }
  if (project.active_job !== null) return null;
  if (last.status !== "failed" && last.status !== "cancelled") return null;
  return <AttentionPanel bookId={bookId} activeJobId={null} job={last} />;
}
