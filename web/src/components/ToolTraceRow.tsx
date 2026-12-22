"use client";

import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import type { ToolTraceEntry } from "@/lib/types";

interface ToolTraceRowProps {
  trace: ToolTraceEntry;
}

export function ToolTraceRow({ trace }: ToolTraceRowProps) {
  const [open, setOpen] = useState(false);

  return (
    <div className="text-xs border-l-2 border-hairline pl-2.5 my-1">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className={`flex items-center gap-1.5 text-left w-full py-0.5 transition-colors ${
          trace.isError ? "text-danger" : "text-muted hover:text-ink"
        }`}
      >
        {open ? (
          <ChevronDown className="w-3.5 h-3.5 shrink-0" />
        ) : (
          <ChevronRight className="w-3.5 h-3.5 shrink-0" />
        )}
        <span className="truncate">
          {trace.callSummary}
          {trace.resultSummary ? ` · ${trace.resultSummary}` : ""}
        </span>
      </button>

      {open && (
        <div className="mt-1.5 mb-2 rounded border border-hairline bg-subtle p-2.5 font-mono text-[11px] text-secondary space-y-2 overflow-x-auto">
          <div>
            <div className="text-[10px] uppercase tracking-wider text-muted mb-0.5">
              call · {trace.name}
            </div>
            <pre className="whitespace-pre-wrap break-all">
              {JSON.stringify(trace.arguments ?? {}, null, 2)}
            </pre>
          </div>
          {trace.result && (
            <div className="pt-2 border-t border-hairline">
              <div className="text-[10px] uppercase tracking-wider text-muted mb-0.5">result</div>
              <pre className="whitespace-pre-wrap break-all max-h-48 overflow-y-auto">
                {JSON.stringify(trace.result, null, 2)}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
