import { Link, NavLink, Route, Routes } from "react-router-dom";
import VideosPage from "./pages/VideosPage";
import WorkspacePage from "./pages/WorkspacePage";
import AnalysisPage from "./pages/AnalysisPage";
import BatchNewPage from "./pages/BatchNewPage";
import BatchPage from "./pages/BatchPage";
import BatchesPage from "./pages/BatchesPage";

export default function App() {
  return (
    <div className="min-h-screen">
      <header className="border-b-[3px] border-edge bg-accent text-accent-ink">
        <div className="mx-auto flex max-w-7xl items-center gap-3 px-4 py-3">
          <Link to="/" className="flex items-center gap-2.5 text-xl font-bold tracking-tight">
            <span className="grid h-9 w-9 place-items-center rounded-md border-2 border-[#141414] bg-white shadow-[3px_3px_0_0_#141414]">
              <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="#141414" strokeWidth="2.2" aria-hidden>
                <rect x="3" y="6" width="18" height="12" rx="3" />
                <circle cx="8" cy="12" r="2" />
                <circle cx="16" cy="12" r="2" />
              </svg>
            </span>
            Traffic Vision
          </Link>
          <span className="hidden rounded-full border-2 border-[#141414] bg-white px-2.5 py-0.5 text-xs font-bold uppercase tracking-wider sm:inline">
            UK vehicle counts
          </span>
          <nav className="ml-auto flex gap-2 text-sm">
            {[["/", "Videos"], ["/batches", "Batches"]].map(([to, label]) => (
              <NavLink key={to} to={to} end={to === "/"}
                className={({ isActive }) => `rounded-md border-2 border-[#141414] px-3 py-1 font-bold transition-transform ${
                  isActive ? "translate-x-[2px] translate-y-[2px] bg-[#141414] text-[#ffcf33]"
                    : "bg-white text-[#141414] shadow-[3px_3px_0_0_#141414] hover:-translate-x-px hover:-translate-y-px"}`}>
                {label}
              </NavLink>
            ))}
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-6">
        <Routes>
          <Route path="/" element={<VideosPage />} />
          <Route path="/videos/:videoId" element={<WorkspacePage />} />
          <Route path="/analyses/:analysisId" element={<AnalysisPage />} />
          <Route path="/batches" element={<BatchesPage />} />
          <Route path="/batches/new" element={<BatchNewPage />} />
          <Route path="/batches/:batchId" element={<BatchPage />} />
          <Route path="*" element={<p className="text-ink-2">Page not found.</p>} />
        </Routes>
      </main>
    </div>
  );
}
