import { GetStaticProps } from "next";
import Link from "next/link";
import SEO from "@/components/SEO";
import { PageShell } from "@/components/layout/page-shell";
import { CalculatorGate } from "@/components/pricing/calculator-gate";
import { getDictionary } from "@/lib/dictionary";
import type { Dictionary } from "@/lib/dictionary";

interface Props {
  dictionary: Dictionary;
}

export default function MotorcycleCalculatorPage({ dictionary }: Props) {
  return (
    <>
      <SEO
        dictionary={{
          ...dictionary,
          metadata: {
            ...dictionary.metadata,
            title: "Калькулятор мото | доставка и растаможка в РБ",
            description:
              "Расчёт мотоцикла из США по ссылке Bid.cars: аукционные сборы, доставка и растаможка в РБ по объёму двигателя.",
          },
        }}
        lang="ru"
        path="/calculator/moto/"
      />
      <PageShell
        title="Мото"
        description="Мотоцикл из США по ссылке Bid.cars: аукционные сборы, доставка и растаможка в РБ по объёму двигателя."
      >
        <CalculatorGate calc="moto" />
        <p className="mt-8 text-sm text-text-muted">
          <Link href="/calculator/" className="font-medium text-accent-dark underline underline-offset-2">
            Все калькуляторы
          </Link>
          {" · "}
          <Link href="/calculator/vosstanovlenie/" className="font-medium text-accent-dark underline underline-offset-2">
            Авто под восстановление
          </Link>
          {" · "}
          <Link href="/calculator/usa/" className="font-medium text-accent-dark underline underline-offset-2">
            Машинокомплект США
          </Link>
        </p>
      </PageShell>
    </>
  );
}

export const getStaticProps: GetStaticProps = async () => ({
  props: { dictionary: getDictionary() },
});
