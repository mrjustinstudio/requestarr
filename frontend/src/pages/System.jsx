import { Navigate, Route, Routes } from 'react-router';
import SectionTabs from '../components/SectionTabs.jsx';
import { BackupsSection, StatusPage, TasksPage, UpdatesPage } from './SystemPages.jsx';
import EventsPage from './SystemEvents.jsx';
import Logs from './Logs.jsx';
import { SYSTEM_SECTIONS } from '../system.js';
import { NotFound } from '../components/PageStates.jsx';
import { t } from '../i18n.js';

// System (admins): Status, Tasks, Backup, Updates, Events and Logs, the same pages
// in every one of our apps (DESIGN-RULES.md, B4), with tabs along the top.
export default function System() {
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold leading-tight">{t('System')}</h1>
      <SectionTabs base="/system" sections={SYSTEM_SECTIONS} label={t('System sections')} pick={t('System section')} />
      <Routes>
        <Route path="status" element={<StatusPage />} />
        <Route path="tasks" element={<TasksPage />} />
        <Route path="backup" element={<BackupsSection />} />
        <Route path="updates" element={<UpdatesPage />} />
        <Route path="events" element={<EventsPage />} />
        <Route path="logs" element={<Logs />} />
        <Route index element={<Navigate to="/system/status" replace />} />
        <Route path="*" element={<NotFound as="h2" />} />
      </Routes>
    </div>
  );
}
