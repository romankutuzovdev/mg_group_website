import type { Dictionary } from '@/lib/dictionary';
import { Phone, MapPin, Clock, ExternalLink, Instagram } from 'lucide-react';
import { COMPANY, INSTAGRAM_URL, OFFICE_MAPS } from '@/lib/company';
import Image from 'next/image';
import Link from 'next/link';
import WhatsUpIcon from '../public/whatsapp.svg';

interface FooterProps {
  dictionary: Dictionary;
}

const Footer = ({ dictionary }: FooterProps) => {
  const phones = [
    {
      number: '+375 29 866 88 11',
      hasViber: true,
      hasTelegram: true,
      hasWhatsApp: true,
    },
    {
      number: '+375 29 888 77 80',
      hasViber: true,
      hasTelegram: true,
      hasWhatsApp: true,
    },
    {
      number: '+375 33 617 36 17',
      hasViber: true,
      hasTelegram: false,
      hasWhatsApp: false,
    },
    {
      number: '+1 929 280 98 09',
      hasWhatsApp: true,
      hasTelegram: true,
    }
  ];

  const formatPhoneForLink = (phone: string) => {
    return phone.replace(/\s+/g, '');
  };

  return (
    <footer id="footer" className="hidden border-t border-stone-200/80 bg-stone-950 text-white lg:block">
      <div className="mx-auto max-w-7xl px-3 py-8 sm:px-4 sm:py-10">
        <div className="grid grid-cols-1 gap-6 md:grid-cols-4 md:gap-6">
          <div>
            <h3 className="mb-2 font-display text-2xl font-semibold tracking-tight">
              MG<span className="text-primary">.</span>GROUP
            </h3>
            <p className="text-xs text-white/55 leading-relaxed">
              {dictionary.footer.company.description}
            </p>
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold">Разделы</h3>
            <nav className="flex flex-col gap-1.5 text-xs text-white/55">
              <a href="/avto/" className="hover:text-white transition-colors">
                Каталог авто
              </a>
              <a href="/avto/usa/" className="hover:text-white transition-colors">
                Авто из США
              </a>
              <a href="/avto/china/" className="hover:text-white transition-colors">
                Авто из Китая
              </a>
              <a href="/avto/korea/" className="hover:text-white transition-colors">
                Авто из Кореи
              </a>
              <a href="/avto/uk/" className="hover:text-white transition-colors">
                Авто из Англии
              </a>
              <a href="/mashinokomplekt/" className="hover:text-white transition-colors">
                Машинокомплекты
              </a>
              <a href="/mashinokomplekt/chto-takoe/" className="hover:text-white transition-colors">
                Что такое машинокомплект
              </a>
              <a
                href="/kuplennye-mashinokomplekty/"
                className="hover:text-white transition-colors"
              >
                Купленные комплекты
              </a>
              <a href="/calculator/" className="hover:text-white transition-colors">
                Калькуляторы
              </a>
              <a href="/calculator/usa/" className="hover:text-white transition-colors">
                Просчёт США
              </a>
              <a href="/calculator/angliya/" className="hover:text-white transition-colors">
                Просчёт Англия
              </a>
              <a href="/calculator/vosstanovlenie/" className="hover:text-white transition-colors">
                Восстановление
              </a>
              <Link href="/calculator/moto/" className="hover:text-white transition-colors">
                Мото
              </Link>
              <a href="/calculator/rastamozhka/" className="hover:text-white transition-colors">
                Растаможка
              </a>
              <a href="/otzyvy/" className="hover:text-white transition-colors">
                Отзывы
              </a>
              <a href="/about/" className="hover:text-white transition-colors">
                {dictionary.nav.about}
              </a>
              <a href="/faq/" className="hover:text-white transition-colors">
                {dictionary.nav.faq}
              </a>
              <a href="/contacts/" className="hover:text-white transition-colors">
                {dictionary.nav.contacts}
              </a>
              <a href="/politika-konfidencialnosti/" className="hover:text-white transition-colors">
                Политика конфиденциальности
              </a>
              <a href="/cookies/" className="hover:text-white transition-colors">
                Политика cookies
              </a>
            </nav>
            <p className="mt-4 text-xs font-semibold uppercase tracking-wide text-white/55">
              Города
            </p>
            <nav className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-sm text-white/55">
              <a href="/gorod/minsk/" className="hover:text-white transition-colors">
                Минск
              </a>
              <a href="/gorod/grodno/" className="hover:text-white transition-colors">
                Гродно
              </a>
              <a href="/gorod/brest/" className="hover:text-white transition-colors">
                Брест
              </a>
              <a href="/gorod/vitebsk/" className="hover:text-white transition-colors">
                Витебск
              </a>
              <a href="/gorod/gomel/" className="hover:text-white transition-colors">
                Гомель
              </a>
              <a href="/gorod/mogilev/" className="hover:text-white transition-colors">
                Могилёв
              </a>
            </nav>
          </div>
          <div>
            <h3 className="text-lg font-semibold mb-4">{dictionary.nav.contacts}</h3>
            <div className="grid grid-cols-1 gap-3">
              {phones.map((phone, index) => (
                <div key={index} className="flex items-center">
                  <div className="flex items-center min-w-[200px] gap-2">
                    <Phone className="h-4 w-4 flex-shrink-0 text-white/55" />
                    <a 
                      href={`tel:${formatPhoneForLink(phone.number)}`}
                      className="text-white/55 hover:text-white transition-colors"
                    >
                      {phone.number}
                    </a>
                  </div>
                  <div className="flex items-center gap-2">
                    {phone.hasViber && (
                      <a 
                        href={`viber://chat?number=${formatPhoneForLink(phone.number)}`}
                        className="w-5 h-5"
                        aria-label={`Написать в Viber на номер ${phone.number}`}
                      >
                        <Image
                          src="/viber.svg"
                          alt="Viber"
                          width={20}
                          height={20}
                          className="hover:opacity-80 transition-opacity"
                        />
                      </a>
                    )}
                    {phone.hasTelegram && (
                      <a 
                        href={`https://t.me/${formatPhoneForLink(phone.number)}`}
                        className="w-5 h-5"
                        aria-label={`Написать в Telegram на номер ${phone.number}`}
                      >
                        <Image
                          src="/telegram.svg"
                          alt="Telegram"
                          width={20}
                          height={20}
                          className="hover:opacity-80 transition-opacity"
                        />
                      </a>
                    )}
                    {phone.hasWhatsApp && (
                      <a 
                        href={`https://wa.me/${formatPhoneForLink(phone.number)}`}
                        aria-label={`Написать в WhatsApp на номер ${phone.number}`}
                      >
                         <Image
                          src="/whatsapp.svg"
                          alt="Whatsup"
                          width={25}
                          height={25}
                          className="hover:opacity-80 transition-opacity"
                        />
                      </a>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
          <div>
            <h3 className="text-lg font-semibold mb-4">Адрес</h3>
            <div className="space-y-3">
              <a 
                href={OFFICE_MAPS.google}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-start gap-2 text-white/55 hover:text-white group transition-colors"
              >
                <MapPin className="h-4 w-4 mt-1 flex-shrink-0" />
                <span>{COMPANY.address}</span>
                <ExternalLink className="h-4 w-4 mt-1 opacity-0 group-hover:opacity-100 transition-opacity" />
              </a>
              <div className="flex items-center gap-2 text-white/55">
                <Clock className="h-4 w-4 flex-shrink-0" />
                <span>{COMPANY.hoursWeekdays}<br />{COMPANY.hoursWeekend}</span>
              </div>
              <a
                href={INSTAGRAM_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-2 text-white/55 transition-colors hover:text-white"
                aria-label="Instagram MG.GROUP"
              >
                <Instagram className="h-4 w-4 flex-shrink-0" />
                <span>@mg.group_by</span>
              </a>
            </div>
          </div>
        </div>
        <div className="mt-6 border-t pt-4 text-center text-xs text-white/55">
          <p suppressHydrationWarning>
            {dictionary.footer.copyright.replace("{year}", new Date().getFullYear().toString())}
          </p>
        </div>
      </div>
    </footer>
  );
};

export default Footer;
