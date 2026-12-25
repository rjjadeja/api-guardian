import { GraduationCap } from 'lucide-react';
import { useState } from 'react';
import type { Learning } from '../../api/types';
import { formatNumber } from '../../lib/format';
import { formatDateTime } from '../../lib/time';
import { Notice } from '../../ui/States';

/** Learning needs both enough time and enough requests, so both are shown. */
export function LearningNotice({ learning }: { learning: Learning }) {
  const [now] = useState(Date.now);
  if (learning.complete || !learning.first_event_at) return null;
  const start = Date.parse(learning.first_event_at);
  const end = learning.estimated_completion_at
    ? Date.parse(learning.estimated_completion_at)
    : null;
  const time = end && end > start ? Math.min(1, (now - start) / (end - start)) : null;
  const requests = learning.requests_needed
    ? Math.min(1, learning.requests_seen / learning.requests_needed)
    : 1;
  const progress = Math.round(Math.min(time ?? 1, requests) * 100);
  return (
    <Notice icon={GraduationCap}>
      <div className="row spread">
        <strong>Learning what is normal for this service</strong>
        <span className="muted small num">
          {formatNumber(learning.requests_seen)} of {formatNumber(learning.requests_needed)}{' '}
          requests
        </span>
      </div>
      <p className="muted">
        Until this is done, detections that need a baseline stay silent.
        {end !== null && ` Expected to finish ${formatDateTime(end)}.`}
      </p>
      <div
        className="progress"
        role="progressbar"
        aria-label="Learning progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={progress}
      >
        <span style={{ width: `${progress}%` }} />
      </div>
    </Notice>
  );
}
