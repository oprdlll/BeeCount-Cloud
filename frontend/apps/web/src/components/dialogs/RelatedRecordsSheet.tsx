import type { WorkspaceTransaction } from '@beecount/api-client'
import { Button, Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle, useT } from '@beecount/ui'
import { ChevronRight } from 'lucide-react'

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  current: WorkspaceTransaction
  related: WorkspaceTransaction[]
  loading?: boolean
  onSelect?: (tx: WorkspaceTransaction) => void
}

function amountText(tx: WorkspaceTransaction): string {
  const sign = tx.tx_type === 'income' ? '+' : tx.tx_type === 'expense' ? '−' : ''
  return `${sign}${tx.amount.toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`
}

/**
 * 关联记录底部抽屉 — 参考支付宝「账单详情 → 查看关联记录」。
 * 上半部分展示当前账单,下半部分列出同一关联键下的其他账单,点击可切换详情。
 */
export function RelatedRecordsSheet({
  open,
  onOpenChange,
  current,
  related,
  loading = false,
  onSelect,
}: Props) {
  const t = useT()

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="bottom"
        className="mx-auto max-w-md rounded-t-2xl px-4 pb-3 pt-5 sm:rounded-t-2xl"
      >
        <SheetHeader className="space-y-1 pb-4 text-left">
          <SheetTitle className="text-sm font-normal text-muted-foreground">
            {t('detail.related.title')}
          </SheetTitle>
          <SheetDescription className="text-xs text-muted-foreground/80">
            {t('detail.related.hint')}
          </SheetDescription>
        </SheetHeader>

        <div className="max-h-[60dvh] space-y-3 overflow-y-auto pb-3">
          {/* 当前账单 */}
          <section className="rounded-2xl bg-muted/40 px-4 py-3.5">
            <div className="text-sm font-medium">{t('detail.related.current')}</div>
            <div className="mt-2 flex items-center justify-between gap-3 text-sm">
              <span className="truncate text-muted-foreground">
                {current.note || t('detail.transaction.note')}
              </span>
              <span className="shrink-0 font-medium tabular-nums text-foreground">
                {amountText(current)}
              </span>
            </div>
          </section>

          {/* 其他关联账单 */}
          <section className="rounded-2xl bg-muted/40 px-4 py-3.5">
            <div className="text-sm font-medium">{t('detail.related.others')}</div>
            {loading ? (
              <div className="py-4 text-xs text-muted-foreground">{t('common.loading')}</div>
            ) : related.length === 0 ? (
              <div className="py-4 text-xs text-muted-foreground">
                {t('detail.related.empty')}
              </div>
            ) : (
              <div className="mt-1 divide-y divide-border/40">
                {related.map((item) => {
                  const row = (
                    <>
                      <span className="truncate text-muted-foreground">
                        {item.note || t('detail.transaction.note')}
                      </span>
                      <span className="flex shrink-0 items-center gap-1 font-medium tabular-nums text-foreground">
                        {amountText(item)}
                        {onSelect ? <ChevronRight className="h-3.5 w-3.5 text-muted-foreground/60" /> : null}
                      </span>
                    </>
                  )
                  return onSelect ? (
                    <button
                      key={item.id}
                      type="button"
                      className="flex w-full items-center justify-between gap-3 py-3 text-left text-sm transition-opacity hover:opacity-70"
                      onClick={() => {
                        onSelect(item)
                        onOpenChange(false)
                      }}
                    >
                      {row}
                    </button>
                  ) : (
                    <div key={item.id} className="flex items-center justify-between gap-3 py-3 text-sm">
                      {row}
                    </div>
                  )
                })}
              </div>
            )}
          </section>
        </div>

        <SheetFooter className="mt-0 border-t border-border/40 pt-2">
          <Button
            variant="ghost"
            className="w-full text-sm text-muted-foreground"
            onClick={() => onOpenChange(false)}
          >
            {t('dialog.cancel')}
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  )
}
