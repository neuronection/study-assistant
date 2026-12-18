import { PlugZap } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { McpConnectorsCard } from './McpConnectorsCard'
import { CalendarCard } from './CalendarCard'

// Tools → connectors section (ADR-0033, domain tools.connectors): external
// MCP client connectors plus a pointer to the single Connected clients
// surface (tools.mcp-server). Web sources moved to their own tools section
// (tools.web-sources) in plan 27 Phase 2.
export function ConnectorsSection() {
  const { t } = useTranslation()
  return (
    <div className="space-y-4">
      <CalendarCard />
      <McpConnectorsCard />
      <Card data-testid="mcp-connected-clients-pointer">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-sm">
            <PlugZap className="size-4 shrink-0" aria-hidden />
            {t('settings.connectedClients.title')}
          </CardTitle>
          <CardDescription>
            {t('settings.connectedClients.description')}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button asChild variant="outline" size="sm" className="min-h-11">
            <a href="/settings?tab=tools&section=mcp-server">
              {t('settings.connectedClients.open')}
            </a>
          </Button>
        </CardContent>
      </Card>
    </div>
  )
}
