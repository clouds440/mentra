import { PanelLeft } from 'lucide-react';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router';
import { AppSidebar } from '../components/navigation/AppSidebar';
import { NotificationBell } from '../components/notifications/NotificationBell';
import { IconButton } from '../components/ui/IconButton';
import { useResizableSidebar } from '../hooks/useResizableSidebar';
import { useAuth } from '../components/auth/AuthProvider';
import { SidePanel, SidePanelTrigger } from '../components/workspace/SidePanel';
import { PinnedSourcesProvider } from '../components/workspace/PinnedSources';
import { AnnotationDraftProvider, useResetNewChatExcerpts } from '../components/workspace/SourceAnnotations';
import { SidePanelProvider } from '../components/workspace/sidePanelState';
import { ChatManagementFeedback } from '../components/chat/ChatCollection';
import { lastVisitedCourse, rememberCourseVisit } from '../services/courseVisit';

export function AppLayout() {
  const { identity } = useAuth();
  return <SidePanelProvider key={identity?.learner_id}><PinnedSourcesProvider><AnnotationDraftProvider><AppWorkspace /></AnnotationDraftProvider></PinnedSourcesProvider></SidePanelProvider>;
}

function AppWorkspace() {
  const owner = useAuth().identity?.learner_id;
  const location = useLocation();
  const navigate = useNavigate();
  const sidebar = useResizableSidebar();
  const { collapsed } = sidebar;
  const [mobileOpen, setMobileOpen] = useState(false);
  const [newChatKey, setNewChatKey] = useState(0);
  const [newChatPending, setNewChatPending] = useState(false);
  const lastCourse = useRef<string | null>(lastVisitedCourse(owner));
  const [selectedCourse, setSelectedCourse] = useState<string | null>(null);
  const courseMode = location.pathname === '/' && new URLSearchParams(location.search).get('mode') === 'course';
  const selectCourse = useCallback((id: string | null) => {
    if (id) { lastCourse.current = id; rememberCourseVisit(owner, id); }
    setSelectedCourse(id);
  }, [owner]);
  const enterCourseMode = useCallback(() => {
    setSelectedCourse(lastCourse.current);
  }, []);
  // Router transitions and local state can commit separately. Keep the old
  // composer inert until the destination and its draft reset have committed.
  useLayoutEffect(() => { setNewChatPending(false); }, [location.key]);
  const isChat = location.pathname === '/' || location.pathname.startsWith('/chat/');
  useEffect(() => {
    if (isChat) return;
    const main = document.getElementById('workspace-main');
    main?.focus({ preventScroll: true });
  }, [location.pathname]);

  const resetExcerpts = useResetNewChatExcerpts();
  const startNewChat = useCallback(() => {
    resetExcerpts();
    setNewChatPending(true);
    setNewChatKey((key) => key + 1);
    navigate('/');
  }, [navigate, resetExcerpts]);
  const chatContext = useMemo(() => ({ newChatKey, newChatPending, startNewChat, selectedCourse, enterCourseMode }),
    [newChatKey, newChatPending, startNewChat, selectedCourse, enterCourseMode]);

  return (
    <div className={`product-workspace relative flex h-dvh min-h-0 overflow-hidden bg-background text-foreground ${sidebar.resizing ? 'select-none' : ''}`}>
      <a href="#workspace-main" className="skip-link">Skip to content</a>
      <AppSidebar
        collapsed={collapsed}
        width={sidebar.width}
        resizing={sidebar.resizing}
        resizeHandle={<div {...sidebar.handleProps} className="group absolute inset-y-0 -right-1 z-30 hidden w-2 cursor-col-resize touch-none items-center justify-center outline-none lg:flex" title="Drag to resize · Double-click to reset"><span aria-hidden="true" className={`h-full w-0.5 rounded-full transition-colors duration-150 group-hover:bg-accent/50 group-focus-visible:bg-accent ${sidebar.resizing ? 'bg-accent/60' : ''}`} /></div>}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
        onNewChat={startNewChat}
        courseMode={courseMode}
        selectedCourse={selectedCourse}
        onSelectCourse={selectCourse}
      />
      <div id="workspace-content" className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <div className={`pointer-events-none absolute inset-x-0 top-0 z-30 flex items-start justify-between gap-3 p-3 sm:px-5 ${isChat ? 'chat-floating-controls' : ''}`} aria-label="Workspace controls">
          <div className="flex min-w-0 items-center gap-3">
            <IconButton
              aria-label="Open navigation menu"
              className="workspace-chrome-control pointer-events-auto bg-background lg:hidden"
              onClick={() => setMobileOpen(true)}
              type="button"
            >
              <PanelLeft aria-hidden="true" size={19} />
            </IconButton>
            <IconButton
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              className="workspace-chrome-control pointer-events-auto hidden bg-background lg:inline-flex"
              onClick={sidebar.toggle}
              title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              type="button"
            >
              <PanelLeft aria-hidden="true" size={18} />
            </IconButton>
          </div>
          <div className="pointer-events-auto flex shrink-0 items-center gap-1 rounded-control bg-background"><NotificationBell quiet={isChat} /><SidePanelTrigger /></div>
        </div>
        <main id="workspace-main" tabIndex={-1} className={`min-h-0 min-w-0 flex-1 overflow-hidden outline-none ${isChat ? '' : 'pt-14'}`}>
          <Outlet context={chatContext} />
        </main>
        <ChatManagementFeedback />
      </div>
      <SidePanel />
    </div>
  );
}
