import { LifeBuoy } from "lucide-react";
import type { CrisisPayload } from "@/lib/api/types";
import { phoneLink } from "@/lib/crisis";

type Props = {
  crisis: CrisisPayload;
  onShowAgain: () => void;
};

/**
 * Stays in the chat after the crisis dialog closes, in place of Mirror's reply, so the
 * resources stay one tap away. Contacts come from the gateway's crisis event, never the browser.
 */
export function CrisisNote({ crisis, onShowAgain }: Props) {
  return (
    <div
      role="note"
      aria-label="Crisis support"
      className="w-full max-w-[78%] rounded-2xl rounded-bl-md bg-lowmood px-4 py-3 text-sm text-body"
    >
      <p className="font-medium text-safety">You don&apos;t have to go through this alone.</p>
      <ul className="mt-2 space-y-1.5">
        {crisis.resources.map((r) => {
          const href = phoneLink(r.contact);
          return (
            <li key={r.name} className="flex items-center gap-2">
              <LifeBuoy className="h-4 w-4 shrink-0 text-safety" />
              {href ? (
                <a href={href} className="underline">
                  {r.name} · {r.contact}
                </a>
              ) : (
                <span>
                  {r.name} · {r.contact}
                </span>
              )}
            </li>
          );
        })}
      </ul>
      <button type="button" onClick={onShowAgain} className="mt-2 text-xs text-muted-ink underline">
        Show the support message again
      </button>
    </div>
  );
}
