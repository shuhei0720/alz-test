import { Route, Routes } from "react-router";
import { useRefreshAfterAway, useSession } from "./api";
import { useScrollMemory } from "./arrival";
import { Shell } from "./components/Shell";
import { ErrorState, Loading, PageBoundary } from "./components/States";
import { defineText, useText } from "./i18n";
import { AddressesPage } from "./pages/Addresses";
import { Admin } from "./pages/Admin";
import { AdminRecommendations } from "./pages/AdminRecommendations";
import { AgentsPage, ConversationPage, InvestigatePage } from "./pages/Agents";
import { AllocationPage } from "./pages/Allocation";
import { Diagram } from "./pages/Diagram";
import { Docs } from "./pages/Docs";
import { Home } from "./pages/Home";
import { Learn } from "./pages/Learn";
import { LedgerPage } from "./pages/Ledger";
import { NotFound } from "./pages/NotFound";
import { RequestDetail } from "./pages/RequestDetail";
import { RequestNew } from "./pages/RequestNew";
import { Requests } from "./pages/Requests";
import { SubscriptionPage } from "./pages/Subscription";
import { TeamPage, TeamsPage } from "./pages/Teams";

const TEXT = defineText(
  { loading: "ポータルを読み込んでいます" },
  { loading: "Loading the portal" },
);

export function App() {
  const text = useText(TEXT);
  const session = useSession();
  useScrollMemory();
  useRefreshAfterAway();

  if (session.isPending) {
    return (
      <div className="site">
        <div className="columns">
          <Loading label={text.loading} />
        </div>
      </div>
    );
  }
  if (session.isLoadingError) {
    return (
      <div className="site">
        <div className="columns">
          <ErrorState error={session.error} onRetry={() => session.refetch()} />
        </div>
      </div>
    );
  }

  return (
    <Shell session={session.data}>
      <PageBoundary>
        <Routes>
          <Route path="/" element={<Home session={session.data} />} />
          <Route path="/diagram" element={<Diagram session={session.data} />} />
          <Route path="/subscriptions/:id" element={<SubscriptionPage session={session.data} />} />
          <Route path="/ledger" element={<LedgerPage session={session.data} />} />
          <Route path="/ledger/dns" element={<LedgerPage session={session.data} view="dns" />} />
          <Route
            path="/ledger/firewall"
            element={<LedgerPage session={session.data} view="firewall" />}
          />
          <Route
            path="/ledger/exemptions"
            element={<LedgerPage session={session.data} view="exemptions" />}
          />
          <Route
            path="/ledger/access"
            element={<LedgerPage session={session.data} view="access" />}
          />
          <Route path="/costs" element={<AllocationPage session={session.data} />} />
          <Route path="/addresses" element={<AddressesPage session={session.data} />} />
          <Route path="/teams" element={<TeamsPage />} />
          <Route path="/teams/:name" element={<TeamPage />} />
          <Route path="/requests" element={<Requests session={session.data} />} />
          <Route path="/requests/new" element={<RequestNew session={session.data} />} />
          <Route path="/requests/new/:kind" element={<RequestNew session={session.data} />} />
          <Route path="/requests/:id" element={<RequestDetail session={session.data} />} />
          <Route path="/consult" element={<AgentsPage session={session.data} />} />
          <Route path="/consult/:id" element={<ConversationPage />} />
          <Route path="/docs" element={<Docs session={session.data} />} />
          <Route path="/docs/:id" element={<Docs session={session.data} />} />
          {/* 学習資料。サインインしていればだれでも読める（中身は、公開のリポジトリの文書と同じ）。 */}
          <Route path="/learn" element={<Learn session={session.data} />} />
          <Route path="/learn/:id" element={<Learn session={session.data} />} />
          <Route path="/admin" element={<Admin session={session.data} />} />
          <Route
            path="/admin/recommendations"
            element={<AdminRecommendations session={session.data} />}
          />
          <Route path="/admin/investigate" element={<InvestigatePage session={session.data} />} />
          <Route path="/admin/investigate/:id" element={<ConversationPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </PageBoundary>
    </Shell>
  );
}
