import { useRef, useState } from 'react';
import MoreMenu from './MoreMenu.jsx';
import RequestOptions from './RequestOptions.jsx';
import { ReportProblem } from './ReportProblem.jsx';
import { onServer } from '../problems.js';
import { useRights } from '../setUp.js';
import { NO_OPTIONS, optionsOffered } from '../requestOptions.js';
import { useFocusLater } from '../focusLater.js';
import { useToast } from '../toasts.js';
import { t } from '../i18n.js';

const OPTIONS_BOX = 'page-request-options';
const REPORT_BOX = 'page-report';

// A book or comic page's actions in one row (DESIGN-RULES C2.5): the main
// action (children), then "…" with Request options and Report a problem.
// What they open shows under the row; Hide or Cancel puts focus back on
// "…". options: RequestOptions' value, onChange, people and onPeople, or
// null when there's nothing to ask for. report: the item to report, or
// null.
export default function PageActions({ item, title, options, report, children }) {
  const [open, setOpen] = useState(null);
  const toast = useToast();
  const focusLater = useFocusLater();
  const moreButton = useRef(null);
  const rights = useRights();
  const offered = !!options && optionsOffered(rights, item.kind);
  // Once there's nothing to ask for (it got requested), the open options
  // box is gone for good: it comes back closed.
  const [wasOffered, setWasOffered] = useState(offered);
  if (offered !== wasOffered) {
    setWasOffered(offered);
    if (!offered && open === 'options') setOpen(null);
  }
  const target = report && rights.report ? onServer(report) : null;
  const show = (which, box) => {
    setOpen(which);
    focusLater(box);
  };
  const shut = () => {
    setOpen(null);
    focusLater(moreButton);
  };
  const more = [
    offered && open !== 'options' && { label: t('Request options…'), onSelect: () => show('options', OPTIONS_BOX) },
    offered && open === 'options' && {
      label: t('Hide request options'),
      onSelect: () => {
        setOpen(null);
        options.onChange(NO_OPTIONS);
      },
    },
    target && open !== 'report' && { label: t('Report a problem'), onSelect: () => show('report', REPORT_BOX) },
  ].filter(Boolean);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {children}
        <MoreMenu ref={moreButton} label={t('More for {title}', { title })} items={more} />
      </div>
      {offered && (
        <div className="max-w-lg">
          <RequestOptions boxId={OPTIONS_BOX} item={item} {...options} open={open === 'options'} onClose={shut} />
        </div>
      )}
      {target && open === 'report' && (
        <div id={REPORT_BOX} tabIndex={-1} role="group" aria-label={t('Report a problem with {title}', { title })} className="max-w-lg outline-none"
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.preventDefault();
              shut();
            }
          }}>
          <ReportProblem kind={target.kind} title={title} target={target}
            onCancel={shut}
            onDone={() => {
              shut();
              toast.done(t('Thanks. An admin will look at it.'));
            }} />
        </div>
      )}
    </div>
  );
}
