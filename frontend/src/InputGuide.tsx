import { useSyncExternalStore } from 'react'
import { language, subscribeLocale } from './i18n'

type Copy = readonly [ko: string, en: string]
type Guide = readonly [first: Copy, ...more: Copy[]]

const guides = {
  ledger: [
    ['처음이라면 계좌를 먼저 만들고, 보유자산을 그 계좌에 연결하세요.','Start by adding an account, then link each holding to it.'],
    ['평가액에는 기준일의 현재 금액, 취득원가에는 실제 매입 때 지불한 금액을 적으세요. 예: 가상 현금 1,250,000원. 화면에서 원·만원 중 어떤 단위인지 확인하세요.','Enter the current value as of the valuation date and the amount paid as cost basis. Example: 1,250,000 KRW of fictional cash. Check whether the field uses won or units of 10,000 won.'],
    ['항목을 초안에 반영한 뒤 장부 저장을 눌러야 남습니다. 선택 항목을 모르면 비워 두고, 없음을 확인했을 때만 0을 적으세요.','Apply the entry to the draft, then save the ledger. Leave unknown optional amounts blank; enter 0 only when you know the amount is zero.'],
  ],
  transactions: [
    ['기존 보유분이 있으면 먼저 초기 보유·평가 기준을 확인하고, 이후 거래만 추가하세요.','If you already hold assets, set the opening positions and valuation first, then add only later trades.'],
    ['매수·매도는 수량과 단가를, 이체는 보내는 현금 계좌와 받는 현금 계좌를 확인하세요. 금액은 원 또는 센트 정수이고, USD 단가는 달러입니다. 가상 예: 거래 금액 12,345센트는 123.45달러입니다.','For a buy or sell, check quantity and unit price. For a transfer, check the source and destination cash accounts. Amounts use whole won or cents; USD unit prices use dollars. Fictional example: 12,345 cents is $123.45.'],
    ['미리보기에서 잔액과 원가 변화를 확인하고, 맞을 때만 변경을 확정하세요.','Review the effect on balances and cost basis before confirming changes.'],
  ],
  budget: [
    ['대상 월을 먼저 선택하고, 예산(계획)과 실제 기록(발생한 금액)을 구분하세요.','Choose the month first. Keep planned amounts in the budget and amounts that actually occurred in the actual records.'],
    ['가상 예: 식비 예산 300,000원, 이번 달 실제 식비 240,000원. 정기 구독은 고정비 일정에 적고, 납부가 발생하면 실제 기록으로 관리하세요.','Fictional example: a 300,000 KRW food budget and 240,000 KRW of actual food spending. Put recurring subscriptions in the fixed-cost schedule and track actual payments separately.'],
    ['변경 미리보기로 집계를 확인한 뒤 확정하세요. 기록이 덜 된 달은 완전한 월로 표시하지 마세요.','Review the totals in the change preview, then confirm. Do not mark a month complete until you have recorded it fully.'],
  ],
  review: [
    ['저장 장부를 읽어 자산 구성과 확인이 필요한 항목을 보여주는 화면입니다.','This view reads the saved ledger and shows its allocation and items that need attention.'],
    ['잔액이나 평가액을 고치려면 장부에서 저장하고, 이 화면에서 원본을 다시 읽으세요. 비상금 점검에는 현재 월 필수지출(원)을 사용합니다.','To correct balances or valuations, save changes in the ledger and reload the source here. The emergency-fund check uses current monthly essential spending in won.'],
    ['확인할 수 없는 입력은 “입력 필요”로 읽으세요. 매수·매도 판단이 아닙니다.','Treat missing-input notices as checks to complete, not buy or sell advice.'],
  ],
  snapshots: [
    ['장부 기준일을 해당 월의 마지막 날로 맞추고 저장한 다음 월말 스냅샷을 만드세요.','Set the ledger date to the last day of the month, save it, then create a month-end snapshot.'],
    ['가상 예: 11월 기록은 11월 30일 저장본을 사용합니다. 평가액과 환율은 자동으로 갱신되지 않으니 먼저 확인하세요.','Fictional example: for November, use the ledger saved as of November 30. Valuations and exchange rates do not refresh automatically; check them first.'],
    ['같은 달을 바로잡으면 이전 기록을 지우지 않고 정정본을 추가합니다.','A correction for the same month creates a new version without deleting the original.'],
  ],
  forecast: [
    ['처음에는 간편·상세 입력을 열고, 현재 자산·월 적립·은퇴 후 월 지출부터 정하세요.','Start with the guided inputs for current assets, monthly contributions, and monthly retirement spending.'],
    ['금액은 현재 구매력 기준입니다. 배분과 수익률 가정을 확인하고 전망을 실행하세요. JSON 직접 편집은 필요하지 않습니다.','Enter amounts in today’s purchasing power. Review allocation and return assumptions before running the forecast. You do not need to edit JSON.'],
    ['장부나 가정을 바꾸면 이전 결과와 입력이 달라집니다. 새 실행 결과와 비교하세요.','After changing the ledger or assumptions, run again and compare results because the previous run keeps its original inputs.'],
  ],
  income: [
    ['가구 기준일과 나이를 확인한 뒤 소득원별로 개시·종료 나이와 예상 수령액을 적으세요.','Check the household date and ages, then enter the start and end ages and expected payment for each income source.'],
    ['월 수령액과 연간 납입액은 다른 칸입니다. 선택한 원·만원 단위와 표시된 월·연 단위를 함께 확인하세요.','Monthly income and yearly contributions are different fields. Check both the selected won/10,000-won unit and the monthly/yearly label.'],
    ['계좌에서 꺼내 받는 연금은 같은 잔액을 별도 소득으로 다시 적지 마세요. 미리보기에서 은퇴와 소득 개시의 공백을 확인한 뒤 저장하세요.','Do not record the same pension balance again as separate income. Preview the gap between retirement and the start of income before saving.'],
  ],
  spending: [
    ['은퇴 초기에 필요한 월 생활비를 총액 또는 항목별 중 한 방식으로 입력하세요.','Enter early retirement monthly spending as a total or by category, not both.'],
    ['반드시 필요한 지출과 줄일 수 있는 지출을 나누세요. 주거·의료·보험 비용을 별도 관리한다면 생활비에 두 번 넣지 마세요.','Separate essential spending from spending you could reduce. Do not count housing, medical, or insurance expenses twice if you track them separately.'],
    ['월 생활비와 일회성 목돈을 다른 칸에 적고, 미리보기에서 합계를 확인한 뒤 저장하세요.','Use separate fields for monthly spending and one-off costs. Check the total in the preview before saving.'],
  ],
  simulation: [
    ['장부, 은퇴 소득원, 은퇴 지출을 먼저 저장한 뒤 이 화면에서 원본을 다시 읽으세요.','Save the ledger, retirement income, and retirement spending first, then reload the sources here.'],
    ['기준일과 원본 버전을 확인하고 저장 원본으로 셀 입력을 만드세요. 세금이나 건보 가정을 모르면 0이라고 단정하지 마세요.','Check the dates and saved versions, then build the inputs from those sources. Do not assume unknown tax or health-insurance amounts are zero.'],
    ['원본이나 가정을 변경한 경우 셀 입력을 다시 만든 뒤 실행하세요. 결과는 입력 가정에 따른 시나리오입니다.','Rebuild the inputs after changing a source or assumption, then run the simulation. Results are scenarios based on those assumptions.'],
  ],
  tax: [
    ['기준일과 계좌 유형을 먼저 고르고, 납입액은 해당 계좌의 금액으로 각각 입력하세요.','Choose the assessment date and account type first, then enter the contributions for the relevant account.'],
    ['ISA는 평가액과 세법상 순손익이 다릅니다. 연금은 연금저축 납입액과 퇴직연금 납입액을 구분하세요. 테스트할 때는 가상 예제만 사용하세요.','ISA market value is not the same as taxable net gain or loss. For pensions, separate pension-savings contributions from retirement-pension contributions. Use fictional examples for testing.'],
    ['지원하지 않는 날짜나 확인되지 않은 규칙은 계산하지 않습니다. 통합 전망에는 자동 반영되지 않으며, 사용을 끝내면 세제 임시 입력·결과 지우기로 이 창의 값만 초기화할 수 있습니다.','Unsupported dates and unverified rules are not calculated or fed into the integrated forecast. When finished, clear the temporary tax inputs and result to reset only this tab.'],
  ],
  sharing: [
    ['이미 활성화된 초대 계정만 수신자로 선택할 수 있습니다. 먼저 공유 범위와 만료 시각을 정하세요.','Only activated invited accounts can receive a share. Choose the scope and expiry first.'],
    ['피드백을 받을 때는 필요한 항목만 고르고, 금액이 필요 없다면 숨긴 뒤 미리보기에서 확인하세요.','For feedback, select only the necessary sections. Hide amounts if they are not needed and check the preview.'],
    ['링크는 지정한 사람에게만 직접 전달하세요. 공유가 끝나면 폐기할 수 있습니다.','Send the link directly to the designated recipient only. You can revoke it when feedback is complete.'],
  ],
  account: [
    ['계정 설정에서는 로그인 세션과 내 계정의 이메일·암호를 관리합니다.','Manage login sessions, your email address, and your password in Account settings.'],
    ['이메일 변경은 관리자에게 새 주소로 받은 일회용 코드와 현재 암호가 필요합니다. 변경 후에는 새 주소로 다시 로그인하세요.','To change your email, use the one-time code delivered by the administrator to the new address and your current password. Sign in again with the new address.'],
    ['관리자라면 코드를 발급하기 전에 주소를 확인하고 지정한 사람에게만 직접 전달하세요. 자동 이메일은 발송되지 않습니다.','If you are an administrator, verify the address before issuing a code and deliver it directly to the intended person. No email is sent automatically.'],
  ],
  retirement: [
    ['은퇴 나이, 현재 금융자산, 월 저축액과 은퇴 후 생활비를 가상 값으로 바꾸어 보세요.','Try fictional values for retirement age, current financial assets, monthly savings, and retirement spending.'],
    ['계산기의 금액 칸은 만원 단위입니다. 가상 예: 월 2,500,000원은 250으로 입력합니다.','Calculator amounts are in units of 10,000 won. Fictional example: 2,500,000 KRW per month is entered as 250.'],
    ['현재 가치는 오늘의 구매력, 미래 가치는 당시 표시 금액입니다. 비교할 때 같은 기준을 사용하세요.','Today’s value uses current purchasing power; future value shows the amount at that time. Keep the same basis when comparing results.'],
  ],
  'demo-dashboard': [['대시보드에서 가상 가구를 먼저 살펴보고, 자산군·계좌나 소득·지출 탭에서 값을 바꾸어 보세요. 실제 장부에는 반영되지 않습니다.','Start with the fictional household dashboard, then change an asset or income and spending assumptions. Nothing is applied to your actual ledger.']],
  'demo-assets': [['평가액은 현재 금액, 취득원가는 매입 금액입니다. 원가를 모르는 가상 사례라면 비워 두세요.','Enter the current value and the original purchase cost separately. Leave cost blank in a fictional scenario where it is unknown.']],
  'demo-buckets': [['버킷은 목적별 돈 묶음입니다. 가상 목표액·목표일·월 배분을 바꿔 달성률을 비교하세요.','Buckets group money by purpose. Change the fictional target, deadline, and monthly allocation to compare progress.']],
  'demo-journal': [['왜 보유하는지 가설을 적고, 어떤 사실이 달라지면 다시 살펴볼지 조건을 추가하세요.','Write why you hold the fictional asset and what change would make you revisit that view.']],
  'demo-review': [['점검 항목은 현재 가상 입력으로 계산한 신호입니다. 수치를 바꾸면 어떤 점검이 달라지는지 확인해 보세요.','These checks reflect the current fictional inputs. Change an assumption to see which checks change.']],
  'demo-household': [['가상 가구의 연령, 월 소득, 월 지출을 바꿔 보세요. 일회성 간병비는 월 생활비와 별도로 입력합니다.','Change fictional ages, monthly income, and monthly spending. Enter one-off care costs separately from monthly living costs.']],
  'demo-forecast': [['가상 가구의 예시 결과입니다. 부족이 시작된 시점과 당시 소득·지출의 차이를 먼저 살펴보세요.','This result is for the fictional household. Start by checking when the shortfall begins and the gap between income and spending then.']],
  portfolio: [['종목별 현재 평가액을 원으로 입력하고 가상 수익률과 변동성 가정을 확인하세요. 이 값을 은퇴 설계에 적용할지는 별도로 선택합니다.','Enter each holding’s current value in won and review the fictional return and volatility assumptions. Applying them to the retirement plan is a separate choice.']],
  compare: [['같은 가치 기준에서 결과를 비교하세요. 시나리오를 적용하면 설계 입력이 바뀌며 저장은 별도입니다.','Compare results on the same value basis. Applying a scenario changes the design inputs; saving is a separate step.']],
  method: [['표시된 가정과 계산 범위를 확인하세요. 전망 결과는 가정에 따른 추정이지 보장이 아닙니다.','Review the assumptions and what the calculation covers. Projections are estimates based on those assumptions, not guarantees.']],
} satisfies Record<string, Guide>

export type GuideTopic = keyof typeof guides

export default function InputGuide({ topic, shell = false }: { topic: GuideTopic, shell?: boolean }) {
  const locale = useSyncExternalStore(subscribeLocale, language, language)
  const index = locale === 'ko' ? 0 : 1
  const [first, ...more] = guides[topic]
  return <aside className={shell ? 'shell input-guide' : 'input-guide'} aria-label={locale === 'ko' ? '이 화면의 입력 안내' : 'Guide to this page'}>
    <p><strong>{locale === 'ko' ? '입력 안내' : 'Quick guide'}</strong> {first[index]}</p>
    {more.length > 0 && <details key={topic}>
      <summary>{locale === 'ko' ? '입력 예시와 다음 단계' : 'Examples and next steps'}</summary>
      <ul>{more.map(line => <li key={line[0]}>{line[index]}</li>)}</ul>
    </details>}
  </aside>
}
