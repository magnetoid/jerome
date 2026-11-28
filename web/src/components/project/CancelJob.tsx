import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { PROJECTS_KEY } from "@/hooks/useProjects";
import { detailOf, jobKey, jobsKey, type Job } from "@/lib/jobs";

interface Props {
  bookId: string;
  jobId: number | string;
  /** What the job does, lowercased, as in "Cancel {noun}?". */
  noun: string;
  /** Called once the job is cancelled, after the projects and the book's jobs are refreshed. */
  onCancelled?: () => void;
}

/** Cancel, after a confirm step. A refused cancel shows its reason above the button. */
export default function CancelJob({ bookId, jobId, noun, onCancelled }: Props) {
  const client = useQueryClient();
  const cancel = useMutation({
    mutationFn: () => apiFetch<Job>(`/v1/jobs/${jobId}/cancel`, { method: "POST" }),
    onSuccess: (j) => {
      client.setQueryData(jobKey(jobId), j);
      void client.invalidateQueries({ queryKey: PROJECTS_KEY });
      void client.invalidateQueries({ queryKey: jobsKey(bookId) });
      onCancelled?.();
    },
  });

  return (
    <>
      {cancel.isError && <p role="alert" className="text-sm text-destructive">{detailOf(cancel.error)}</p>}
      <AlertDialog>
        <AlertDialogTrigger asChild>
          <Button variant="outline">Cancel</Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Cancel {noun}?</AlertDialogTitle>
            <AlertDialogDescription>
              Work already finished is kept. You can resume later.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep going</AlertDialogCancel>
            <AlertDialogAction onClick={() => cancel.mutate()}>Cancel {noun}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
