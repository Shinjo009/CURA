import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useStickToBottom } from "../hooks/useStickToBottom";
import { useCuraChat } from "../hooks/useCuraChat";
import { useMe } from "../hooks/useMe";
import { AppShell } from "../components/AppShell";
import { Composer } from "../components/Composer";
import { CuraHeader } from "../components/CuraHeader";
import { DocumentPanel } from "../components/DocumentPanel";
import { MessageList } from "../components/MessageList";
import { ConversationSidebar } from "../components/ConversationSidebar";
import { ExploreJourney } from "../components/explore/ExploreJourney";
import { useCategoryThread } from "../hooks/useCategoryThread";
import { WelcomeExperience } from "../components/WelcomeExperience";
import type { ContextRef } from "../types/chat";
import { useOverview } from "../hooks/useOverview";
import { useHealthView } from "../hooks/useHealthOverview";
import { MarkerPanel } from "../components/marker/MarkerPanel";
import { MarkerPanelProvider } from "../components/marker/MarkerPanelContext";
import { useDocumentUpload } from "../hooks/useDocumentUpload";
import { PageDropZone } from "../components/documents/PageDropZone";
import { ReviewValues } from "../components/documents/ReviewValues";
import { listConversationState, sendFeedback } from "../lib/api";
import { landingQuestions } from "../welcome/homeQuestions";
import { hasRecentConversation, selectGreeting, type GreetingChoice } from "../welcome/selectGreeting";
import { markReportsExplored, readVisit, type HomeVisit } from "../welcome/visitState";

export function CuraPage() {
  const {
    messages,
    loading,
    processingSteps,
    error,
    failed,
    retryFailed,
    send,
    editAndResend,
    conversationId,
    conversationEpoch,
    newConversation,
    resumeConversation,
    stop,
    historyStatus,
  } = useCuraChat();
  const { me, loading: meLoading } = useMe();
  const health = useHealthView();
  const categoryThread = useCategoryThread();
  const [docTick, setDocTick] = useState(0);
  const [selectedDocumentIds, setSelectedDocumentIds] = useState<string[]>([]);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const userTurns = messages.filter((m) => m.role === "user").length;
  const last = messages[messages.length - 1];
  // Changes whenever visible chat content grows: a message, a progress step, a preview, the answer.
  const contentKey = `${messages.length}:${processingSteps.length}:${last?.preview?.length ?? 0}:${last?.content.length ?? 0}`;
  useStickToBottom(scrollRef, contentKey, userTurns);

  function sendWithContext(text: string, documentIds: string[] = [], contextRef?: ContextRef) {
    const ids = Array.from(new Set([...selectedDocumentIds, ...documentIds]));
    return send(text, ids, contextRef);
  }

  const history = useQuery({
    queryKey: ["home-conversations", me?.user_id ?? "session"],
    queryFn: listConversationState,
    enabled: !meLoading,
    staleTime: 60_000,
    retry: false,
  });
  const userKey = me?.user_id == null || me.user_id === "" ? "" : String(me.user_id);
  const [visit, setVisit] = useState<HomeVisit | null>(null);
  useEffect(() => {
    if (!userKey) return;
    try {
      setVisit(readVisit(userKey, new Date().toISOString(), window.localStorage, window.sessionStorage));
    } catch {
      setVisit(null);
    }
  }, [userKey]);
  const reportIds = useMemo(() => {
    const ids = new Set<string>();
    for (const finding of Object.values(health.data?.findings || {})) {
      if (finding.report_id) ids.add(finding.report_id);
    }
    return [...ids];
  }, [health.data]);
  const profileReady = Boolean(me?.profile_available);
  const profileHasReports = Boolean(profileReady && (me?.capabilities.has_blood_report || me?.capabilities.has_bio_ai_report));
  const profileHasNone = Boolean(profileReady && !me?.capabilities.has_blood_report && !me?.capabilities.has_bio_ai_report);
  const viewReady = Boolean(health.data && (health.data.state === "ready" || health.data.state === "partial"));
  const viewHasReports = viewReady && (reportIds.length > 0 || (health.data?.overview.categories?.length ?? 0) > 0 || Object.keys(health.data?.findings || {}).length > 0);
  const reportsKnown = viewReady || (health.isFetched && !health.isError && !health.data && (profileHasReports || profileHasNone));
  const hasReports = viewReady ? viewHasReports : profileHasReports;
  const seen = new Set(visit?.seenReportIds || []);
  const hasUnexploredReport = reportsKnown && hasReports && reportIds.some((id) => !seen.has(id));
  const firstVisitPending = Boolean(history.data?.ok && history.data.items.length === 0 && !visit?.previousVisitAt && (health.isLoading || health.isPending));
  const greeting = me?.home
    ? { id: me.home.id as GreetingChoice["id"], heading: me.home.heading, primary: me.home.primary, supporting: me.home.supporting }
    : meLoading || history.isLoading || history.isPending || !visit || firstVisitPending
    ? null
    : selectGreeting({
        firstName: me?.first_name || me?.display_name || null,
        hasConversations: history.data?.ok ? history.data.items.length > 0 : null,
        reportsKnown,
        hasReports,
        hasUnexploredReport,
        previousVisitAt: visit.previousVisitAt,
        now: new Date().toISOString(),
        hasRecentConversation: history.data?.ok
          ? hasRecentConversation(history.data.items, new Date().toISOString())
          : false,
      });
  const fromSnapshot = viewReady
    ? Object.entries(health.data?.suggested_questions || {})
        .flatMap(([categoryId, texts]) =>
          (texts || []).filter(Boolean).map((text) => ({
            text,
            contextRef: {
              type: "bio_ai_report" as const,
              source: "supershyft" as const,
              entry_point: "health_area" as const,
              category_id: categoryId,
              snapshot_version: health.data?.snapshot_version,
            },
          })),
        )
        .slice(0, 4)
    : [];
  const questions = fromSnapshot.length
    ? fromSnapshot
    : landingQuestions(
        me?.starters,
        reportsKnown,
        hasReports,
        Object.values(health.data?.findings || {}),
      );
  const [showExplore, setShowExplore] = useState(false);
  const [place, setPlace] = useState<"home" | "overview" | "category" | "marker" | "risk">("home");
  const [categoryId, setCategoryId] = useState<string | null>(null);
  const [findingId, setFindingId] = useState<string | null>(null);
  const spots = useRef<Record<string, number>>({});
  const spotKey = `${place}|${categoryId ?? ""}|${findingId ?? ""}`;
  function rememberScroll() {
    if (scrollRef.current) spots.current[spotKey] = scrollRef.current.scrollTop;
  }
  function askFromOverview(text: string, contextRef: ContextRef) {
    rememberScroll();
    setShowExplore(false);
    void sendWithContext(text, [], contextRef);
  }
  useLayoutEffect(() => {
    if (showExplore && scrollRef.current) scrollRef.current.scrollTop = spots.current[spotKey] || 0;
  }, [showExplore, spotKey]);

  // One step back each time: out of an opened card, then out of the overview, then out of a chat.
  const started = messages.length > 0;
  const goBack = !showExplore && started
    ? () => setShowExplore(true)
    : showExplore && place !== "overview"
      ? () => {
          rememberScroll();
          setPlace(place === "category" ? "overview" : "category");
        }
      : showExplore
        ? () => setShowExplore(false)
        : undefined;

  const overview = useOverview();
  const [markerKey, setMarkerKey] = useState<string | null>(null);
  const markers = overview.data?.markers || [];
  const panelMarker = markers.find((m) => m.key === markerKey) || null;
  const markerPanel = {
    has: (key: string | null | undefined) => Boolean(key && markers.some((m) => m.key === key && (m.history?.length ?? 0) > 0)),
    open: (key: string) => setMarkerKey(key),
  };

  function askAboutMarker(text: string, contextRef: ContextRef) {
    // On narrow screens the panel is a sheet over the chat; get it out of the way of the answer.
    if (typeof window.matchMedia === "function" && window.matchMedia("(max-width: 1100px)").matches) setMarkerKey(null);
    void sendWithContext(text, [], contextRef);
  }

  const refreshDocuments = useCallback(() => setDocTick((n) => n + 1), []);
  const uploader = useDocumentUpload(conversationId, refreshDocuments);
  const [reviewId, setReviewId] = useState<string | null>(null);

  function compareDocument(documentId: string) {
    setReviewId(null);
    void sendWithContext("Compare my uploaded report with my SuperShyft results", [documentId]);
  }

  function askAboutDocument(documentId: string) {
    setReviewId(null);
    setSelectedDocumentIds((ids) => Array.from(new Set([...ids, documentId])));
    window.setTimeout(() => inputRef.current?.focus(), 0);
  }

  function startNew() {
    newConversation();
    setShowExplore(false);
    setPlace("overview");
    setCategoryId(null);
    setFindingId(null);
    setSelectedDocumentIds([]);
    setDrawerOpen(false);
  }

  return (
    <MarkerPanelProvider value={markerPanel}>
    <AppShell
      drawerOpen={drawerOpen}
      onCloseDrawer={() => setDrawerOpen(false)}
      panel={
        panelMarker ? (
          <>
            <button type="button" className="marker-panel-backdrop" aria-label="Close marker details" onClick={() => setMarkerKey(null)} />
            <MarkerPanel marker={panelMarker} onClose={() => setMarkerKey(null)} onAsk={askAboutMarker} />
          </>
        ) : null
      }
      sidebar={
        <ConversationSidebar
          refreshKey={conversationEpoch}
          activeId={conversationId}
          onOpen={(detail) => {
            resumeConversation(detail);
            setShowExplore(false);
            setDrawerOpen(false);
          }}
          onNew={startNew}
          onDeleted={(id) => {
            if (id === conversationId) startNew();
          }}
          mobileOpen={drawerOpen}
          onCloseMobile={() => setDrawerOpen(false)}
        />
      }
    >
      <CuraHeader onOpenSidebar={() => setDrawerOpen(true)} onBack={goBack} />
      <div className="main-scroll" ref={scrollRef}>
        {showExplore && (
          <ExploreJourney
            view={health.data}
            loading={health.isLoading || meLoading}
            error={health.isError}
            name={me?.display_name || me?.first_name || null}
            place={place === "home" ? "overview" : place}
            categoryId={categoryId}
            findingId={findingId}
            onPlace={(next, category, finding) => {
              if (next === "home") {
                setShowExplore(false);
                setPlace("overview");
                return;
              }
              setPlace(next);
              if (category !== undefined) setCategoryId(category);
              if (finding !== undefined) setFindingId(finding ?? null);
            }}
            onAsk={askFromOverview}
            categoryChat={categoryId ? categoryThread.threadFor(categoryId) : undefined}
            onCategoryAsk={categoryId ? (text) => void categoryThread.ask(categoryId, text, { type: "bio_ai_report", source: "supershyft", entry_point: "health_area", category_id: categoryId }) : undefined}
          />
        )}
        {!showExplore && !started && (
          <WelcomeExperience
            greeting={greeting}
            questions={greeting ? questions : []}
            reportsConfirmedAbsent={reportsKnown && !hasReports}
            onSend={(text, ids, ref) => {
              setShowExplore(false);
              void sendWithContext(text, ids, ref);
            }}
            onOpenOverview={() => {
              if (userKey && reportIds.length) {
                try {
                  markReportsExplored(userKey, reportIds, window.localStorage);
                  setVisit((current) => current && { ...current, seenReportIds: [...new Set([...current.seenReportIds, ...reportIds])] });
                } catch {
                  /* exploration state is optional */
                }
              }
              setPlace("overview");
              setCategoryId(null);
              setFindingId(null);
              setShowExplore(true);
            }}
            inputRef={inputRef}
          />
        )}
        <DocumentPanel
          refreshKey={docTick}
          selected={selectedDocumentIds}
          onSelectedChange={setSelectedDocumentIds}
          onReview={setReviewId}
        />
        {!showExplore && <MessageList
          messages={messages}
          onFollowUp={(text) => sendWithContext(text)}
          onAskContext={(text, ref) => sendWithContext(text, [], ref)}
          onMessageFeedback={async (index, rating, comment) => {
            const message = messages[index];
            if (!conversationId || !message?.id) throw new Error("missing message");
            await sendFeedback(conversationId, rating, comment, message.id);
          }}
          onRegenerate={(index) => {
            const prior = [...messages.slice(0, index)].reverse().find((item) => item.role === "user");
            if (prior && !loading) void sendWithContext(prior.content, prior.documentIds || [], prior.contextRef);
          }}
          onEditQuestion={(index, text) => {
            if (!loading) void editAndResend(index, text);
          }}
          editingDisabled={loading}
          processingEvents={loading ? processingSteps : []}
        />}
        {historyStatus === "unavailable" && (
          <div className="error-banner" role="alert">
            <p>Conversation history is unavailable right now. This is not an empty conversation.</p>
          </div>
        )}
        {error && (
          <div className="error-banner" role="alert">
            <p>{error}</p>
            {failed && (
              <button type="button" className="text-button" onClick={retryFailed} disabled={loading}>
                Try again
              </button>
            )}
          </div>
        )}
      </div>
      {!(showExplore && place === "category") ? (
      <div className="composer-dock">
        <Composer
          disabled={loading}
          onSend={sendWithContext}
          restoreText={failed?.text}
          inputRef={inputRef}
          conversationId={conversationId}
          onUploaded={refreshDocuments}
          uploader={uploader}
          onReview={setReviewId}
          voiceEnabled={me?.capabilities?.voice_input !== false}
          onStop={loading ? stop : undefined}
        />
        <footer>
          Cura provides educational information, not diagnosis or medication advice.
        </footer>
      </div>
      ) : null}
      <PageDropZone onFile={(file) => void uploader.upload(file)} />
      <ReviewValues
        documentId={reviewId}
        onOpenChange={(open) => {
          if (!open) setReviewId(null);
        }}
        onCompare={compareDocument}
        onAsk={askAboutDocument}
      />
    </AppShell>
    </MarkerPanelProvider>
  );
}
