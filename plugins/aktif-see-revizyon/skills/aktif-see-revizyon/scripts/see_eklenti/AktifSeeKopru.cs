// Aktif AI Tool - SEE Electrical koprusu (deneysel).
//
// SEE Electrical V8R4'un kendi API'si (See.API.Manager.dll) ile calisan bir eklenti. SEE acilirken
// HKCU\Software\IGE+XAO\See Electrical\Addins altindaki CLSID'leri yukler ve Init(app) cagirir.
// Eklenti "\\.\pipe\AktifSeeKopru" adli bir boru acar; Python tarafi (revizyon/see_kopru.py) her
// baglantida tek satir JSON komut gonderir, tek satir JSON cevap alir. SEE'ye yapilan tum cagrilar
// SEE'nin arayuz is parcaciginda (Control.Invoke) calistirilir.
//
// Derleme ve kayit: see_eklenti\derle.ps1 (yonetici izni gerekmez, yalniz bu kullaniciya kaydeder).
// C# 5 (.NET Framework csc) ile derlenir: string interpolation, ?. vb. kullanmayin.

using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using See.API.Manager;

namespace AktifSee
{
    [ComVisible(true)]
    [Guid("6E1B3C2A-4F7D-4B8E-9A51-2C7E0D9F3A11")]
    [ClassInterface(ClassInterfaceType.None)]
    [ProgId("AktifSee.Kopru")]
    public class Kopru : ISeeAddin
    {
        public const string Surum = "0.3";
        public const string BoruAdi = "AktifSeeKopru";
        const int AzamiAralik = 200000;

        SeeApp app;
        Control ui;
        Thread dinleyici;
        volatile bool durdur;
        SeeProject proje;
        readonly Dictionary<int, SeePage> sayfalar = new Dictionary<int, SeePage>();
        readonly JavaScriptSerializer json = new JavaScriptSerializer();
        SeeSymbol sonSembol;   // imlec modunda yerlestirilen sembol; SEE isini bitirene kadar canli tutulur

        public Kopru()
        {
            json.MaxJsonLength = int.MaxValue;
        }

        // ---------------------------------------------------------------- ISeeAddin
        public bool Init(ISeeApp seeApp)
        {
            try
            {
                Gunluk("Init: surum=" + Surum + " thread=" + Thread.CurrentThread.ManagedThreadId +
                       " apartment=" + Thread.CurrentThread.GetApartmentState() +
                       " app=" + (seeApp == null ? "null" : seeApp.GetType().FullName));
                app = seeApp as SeeApp;
                ui = new Control();
                ui.CreateControl();
                IntPtr tutamac = ui.Handle; // pencere tutamaci bu (SEE arayuz) is parcaciginda olussun
                Gunluk("Arayuz denetimi hazir, tutamac=" + tutamac);
                dinleyici = new Thread(Dinle);
                dinleyici.IsBackground = true;
                dinleyici.Name = "AktifSeeKopru";
                dinleyici.Start();
                return true;
            }
            catch (Exception ex)
            {
                Gunluk("Init HATA: " + ex);
                return false;
            }
        }

        public bool Exit()
        {
            durdur = true;
            Gunluk("Exit");
            return true;
        }

        // ---------------------------------------------------------------- boru sunucusu
        // Varsayilan boru izinleri kisitli istemcilere (ChatGPT/Codex calisma ortami: kisitli belirtec ya da dusuk
        // butunluk) yalniz okuma verir; istemci yazamaz ("Permission denied"). Bu bilgisayardaki istemcilere okuma-yazma
        // verilir, agdan erisim (NU) yasaktir; dusuk butunluk etiketi boru acildiktan sonra eklenir (olusturulurken
        // eklemek ayricalik ister). Izinli acilamazsa varsayilan izinlerle acilir.
        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern bool ConvertStringSecurityDescriptorToSecurityDescriptorW(string sddl, uint surum, out IntPtr sd,
                                                                               IntPtr uzunluk);
        [DllImport("advapi32.dll", SetLastError = true)]
        static extern bool GetSecurityDescriptorSacl(IntPtr sd, out bool var, out IntPtr sacl, out bool varsayilan);
        [DllImport("advapi32.dll")]
        static extern uint SetSecurityInfo(IntPtr h, int tur, uint bilgi, IntPtr sahip, IntPtr grup, IntPtr dacl,
                                           IntPtr sacl);
        [DllImport("kernel32.dll")]
        static extern IntPtr LocalFree(IntPtr p);

        static void DusukButunlukEtiketi(NamedPipeServerStream boru)
        {
            IntPtr sd;
            if (!ConvertStringSecurityDescriptorToSecurityDescriptorW("S:(ML;;NW;;;LW)", 1, out sd, IntPtr.Zero)) return;
            try
            {
                bool var, varsayilan;
                IntPtr sacl;
                if (GetSecurityDescriptorSacl(sd, out var, out sacl, out varsayilan))
                    SetSecurityInfo(boru.SafePipeHandle.DangerousGetHandle(), 6 /* SE_KERNEL_OBJECT */,
                                    0x10 /* LABEL_SECURITY_INFORMATION */, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, sacl);
            }
            finally { LocalFree(sd); }
        }

        NamedPipeServerStream BoruAc()
        {
            try
            {
                string ben = WindowsIdentity.GetCurrent().User.Value;
                var izin = new PipeSecurity();
                izin.SetSecurityDescriptorSddlForm("D:(D;;GA;;;NU)(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;" + ben + ")" +
                                                   "(A;;GRGW;;;WD)(A;;GRGW;;;RC)(A;;GRGW;;;AC)");
                var boru = new NamedPipeServerStream(BoruAdi, PipeDirection.InOut, 1, PipeTransmissionMode.Byte,
                                                     PipeOptions.None, 0, 0, izin, HandleInheritability.None,
                                                     PipeAccessRights.ChangePermissions | PipeAccessRights.TakeOwnership);
                try { DusukButunlukEtiketi(boru); } catch (Exception) { }
                return boru;
            }
            catch (Exception)
            {
                return new NamedPipeServerStream(BoruAdi, PipeDirection.InOut, 1, PipeTransmissionMode.Byte,
                                                 PipeOptions.None);
            }
        }

        void Dinle()
        {
            while (!durdur)
            {
                try
                {
                    using (var boru = BoruAc())
                    {
                        boru.WaitForConnection();
                        var okur = new StreamReader(boru, new UTF8Encoding(false));
                        string satir = okur.ReadLine();
                        string cevap = Isle(satir);
                        byte[] veri = new UTF8Encoding(false).GetBytes(cevap + "\n");
                        boru.Write(veri, 0, veri.Length);
                        boru.Flush();
                        try { boru.WaitForPipeDrain(); } catch (IOException) { }
                    }
                }
                catch (Exception ex)
                {
                    Gunluk("Boru HATA: " + ex);
                    Thread.Sleep(500);
                }
            }
        }

        string Isle(string satir)
        {
            var sonuc = new Dictionary<string, object>();
            try
            {
                if (string.IsNullOrEmpty(satir)) throw new ArgumentException("bos komut");
                var istek = json.Deserialize<Dictionary<string, object>>(satir);
                Dictionary<string, object> cevap = null;
                Exception icHata = null;
                ui.Invoke((MethodInvoker)delegate
                {
                    try { cevap = Calistir(istek); }
                    catch (Exception ex) { icHata = ex; }
                });
                if (icHata != null) throw icHata;
                sonuc["tamam"] = true;
                sonuc["sonuc"] = cevap;
            }
            catch (Exception ex)
            {
                Gunluk("Komut HATA: " + satir + " -> " + ex +
                       (ex is COMException ? " HRESULT=0x" + ((COMException)ex).ErrorCode.ToString("X8") : ""));
                sonuc["tamam"] = false;
                sonuc["hata"] = ex.GetType().Name + ": " + ex.Message;
            }
            return json.Serialize(sonuc);
        }

        // ---------------------------------------------------------------- komutlar
        Dictionary<string, object> Calistir(Dictionary<string, object> k)
        {
            string komut = Metin(k, "komut");
            var c = new Dictionary<string, object>();
            switch (komut)
            {
                case "ping":
                    c["surum"] = Surum;
                    c["thread"] = Thread.CurrentThread.ManagedThreadId;
                    c["proje"] = proje == null ? null : proje.FilePathName;
                    break;

                case "proje_ac":
                    proje = app.OpenProject(Metin(k, "yol"));
                    sayfalar.Clear();
                    ProjeBilgisi(c);
                    break;

                case "aktif_proje":
                    proje = app.GetActiveProject();
                    sayfalar.Clear();
                    ProjeBilgisi(c);
                    break;

                case "proje_oku":
                    c["ozellikler"] = Oku(k, delegate(int id) { return Proje().GetPropertyText(id); });
                    break;

                case "proje_yaz":
                {
                    int id = Sayi(k, "id");
                    Proje().SetPropertyText(id, Metin(k, "metin"));
                    c["okunan"] = Proje().GetPropertyText(id);
                    break;
                }

                case "sayfa_ac":
                {
                    SeePage s = Sayfa(Sayi(k, "sayfa"));
                    c["var"] = s != null;
                    if (s != null) c["id"] = s.Id;
                    break;
                }

                case "aktif_sayfa":
                {
                    SeePage s = app.GetActivePage();
                    c["var"] = s != null;
                    if (s != null) { c["id"] = s.Id; sayfalar[s.Id] = s; }
                    break;
                }

                case "sayfa_oku":
                {
                    SeePage s = SayfaZorunlu(Sayi(k, "sayfa"));
                    c["ozellikler"] = Oku(k, delegate(int id) { return s.GetPropertyText(id); });
                    break;
                }

                case "sayfa_yaz":
                {
                    SeePage s = SayfaZorunlu(Sayi(k, "sayfa"));
                    int id = Sayi(k, "id");
                    s.SetPropertyText(id, Metin(k, "metin"));
                    c["okunan"] = s.GetPropertyText(id);
                    break;
                }

                case "sayfa_yenile":
                {
                    SeePage s = SayfaZorunlu(Sayi(k, "sayfa"));
                    s.RefreshTemplate();
                    s.RefreshContent(true);
                    break;
                }

                case "sembol_ekle":
                {
                    SeePage s = SayfaZorunlu(Sayi(k, "sayfa"));
                    // Not: SeeSymbol.Name sembolun kutuphane yoludur ("Kutuphane\Klasor\Sembol"),
                    // cihaz etiketi degildir; etiket "urun" (Product, 160010) ile verilir.
                    var sym = new SeeSymbol(Metin(k, "yol"));
                    sym.X = Ondalik(k, "x", 0);
                    sym.Y = Ondalik(k, "y", 0);
                    if (k.ContainsKey("aci")) sym.Rotation = Ondalik(k, "aci", 0);
                    if (k.ContainsKey("olcek")) sym.Scale = Ondalik(k, "olcek", 1);
                    if (k.ContainsKey("fonksiyon")) sym.Function = Metin(k, "fonksiyon");
                    if (k.ContainsKey("konum")) sym.Location = Metin(k, "konum");
                    if (k.ContainsKey("urun")) sym.Product = Metin(k, "urun");
                    if (k.ContainsKey("ekipman")) sym.Equipment = Metin(k, "ekipman");
                    object oz;
                    if (k.TryGetValue("ozellikler", out oz) && oz is IDictionary)
                    {
                        foreach (DictionaryEntry e in (IDictionary)oz)
                            sym.SetAttribute(Convert.ToInt32(e.Key), Convert.ToString(e.Value));
                    }
                    bool imlec = Mantik(k, "imlec", false);     // sembol imlece baglanir, kullanici yerlestirir
                    bool dogrudan = Mantik(k, "dogrudan", true);
                    bool coklu = Mantik(k, "coklu", false);
                    c["x"] = sym.X; c["y"] = sym.Y; c["olcek"] = sym.Scale; c["aci"] = sym.Rotation;
                    c["xy_ayarli"] = sym.WasXYSet;
                    // Imlec modunda InsertSymbol hemen doner; SEE yerlestirme/ozellik penceresinde
                    // nesneyi sonradan kullanir. Yerel kalirsa GC toplar ve OK'ta SEE coker (V8R4).
                    sonSembol = sym;
                    int? sonuc = s.InsertSymbol(sym, imlec, dogrudan, coklu);
                    c["sonuc"] = sonuc.HasValue ? (object)sonuc.Value : null;
                    c["varsayilan_ozellik_sayisi"] = sym.Attributes == null ? 0 : sym.Attributes.Count;
                    break;
                }

                case "tel_ekle":
                {
                    SeePage s = SayfaZorunlu(Sayi(k, "sayfa"));
                    var tel = new SeeWire();
                    object noktalar;
                    if (!k.TryGetValue("noktalar", out noktalar) || !(noktalar is IEnumerable))
                        throw new ArgumentException("eksik alan: noktalar [[x,y],...]");
                    foreach (object n in (IEnumerable)noktalar)
                    {
                        var xy = new List<object>();
                        foreach (object v in (IEnumerable)n) xy.Add(v);
                        tel.AddPoint(Convert.ToInt32(xy[0]), Convert.ToInt32(xy[1]));
                    }
                    if (k.ContainsKey("numara")) tel.WireNumber = Metin(k, "numara");
                    if (k.ContainsKey("kesit")) tel.SizeText = Metin(k, "kesit");
                    if (k.ContainsKey("renk")) tel.ColorText = Metin(k, "renk");
                    int? sonuc = s.InsertWire(tel);
                    c["sonuc"] = sonuc.HasValue ? (object)sonuc.Value : null;
                    break;
                }

                case "sembol_ozellikleri":
                {
                    // Bir sembol dosyasinin varsayilan ozellik anahtarlarini listeler (eklemeden).
                    var sym = new SeeSymbol(Metin(k, "yol"));
                    var d = new Dictionary<string, object>();
                    if (sym.Attributes != null)
                        foreach (var kv in sym.Attributes) d[kv.Key.ToString()] = kv.Value;
                    c["ozellikler"] = d;
                    break;
                }

                case "yeni_sayfa":
                {
                    var arg = new SeeNewPageArg();
                    arg.PageNumber = Sayi(k, "numara");
                    arg.PageType = k.ContainsKey("tur") ? Sayi(k, "tur") : 0;
                    arg.PageTemplate = Metin(k, "sablon");
                    arg.Folder = Metin(k, "klasor");
                    arg.Function = Metin(k, "fonksiyon");
                    arg.Location = Metin(k, "konum");
                    arg.Index = Metin(k, "indeks");
                    arg.Scale = k.ContainsKey("olcek") ? Sayi(k, "olcek") : 1;
                    arg.SymbolScale = k.ContainsKey("sembol_olcek") ? Sayi(k, "sembol_olcek") : 1;
                    SeePage s = Proje().NewPage(arg);
                    c["var"] = s != null;
                    if (s != null) { c["id"] = s.Id; sayfalar[s.Id] = s; }
                    break;
                }

                case "yenile":
                    Proje().RefreshAllPageTemplates();
                    Proje().RefreshAllPages(true);
                    Proje().ReloadProjectTree();
                    break;

                case "kaydet":
                    Proje().Save();
                    break;

                case "kapat":
                    Proje().Close();
                    proje = null;
                    sayfalar.Clear();
                    break;

                case "uzanti":
                    app.RunExtensionCommand(Metin(k, "ad"), Metin(k, "parametre"));
                    break;

                default:
                    throw new ArgumentException("bilinmeyen komut: " + komut);
            }
            return c;
        }

        // ---------------------------------------------------------------- yardimcilar
        delegate string Okuyucu(int id);

        Dictionary<string, object> Oku(Dictionary<string, object> k, Okuyucu oku)
        {
            var d = new Dictionary<string, object>();
            bool boslariDa = k.ContainsKey("bos_da") && Convert.ToBoolean(k["bos_da"]);
            object idler;
            if (k.TryGetValue("idler", out idler) && idler is IEnumerable && !(idler is string))
            {
                foreach (object o in (IEnumerable)idler)
                {
                    int id = Convert.ToInt32(o);
                    string t = oku(id);
                    if (boslariDa || !string.IsNullOrEmpty(t)) d[id.ToString()] = t;
                }
                return d;
            }
            int bas = Sayi(k, "bas"), son = Sayi(k, "son");
            if (son < bas || son - bas > AzamiAralik)
                throw new ArgumentException("gecersiz aralik (en fazla " + AzamiAralik + ")");
            for (int id = bas; id <= son; id++)
            {
                string t = oku(id);
                if (!string.IsNullOrEmpty(t)) d[id.ToString()] = t;
            }
            return d;
        }

        void ProjeBilgisi(Dictionary<string, object> c)
        {
            c["var"] = proje != null;
            if (proje != null)
            {
                c["yol"] = proje.FilePathName;
                c["ad"] = proje.Name;
            }
        }

        SeeProject Proje()
        {
            if (proje == null) proje = app.GetActiveProject();
            if (proje == null) throw new InvalidOperationException("acik proje yok");
            return proje;
        }

        SeePage Sayfa(int id)
        {
            // Sayfa ozellikleri yalniz ETKIN sayfada okunup yazilabiliyor (V8R4 denemesi). Bu yuzden
            // onbellekteki nesneyi dondurmek yerine her seferinde OpenPage ile sayfayi etkinlestir.
            SeePage s = Proje().OpenPage(id);
            if (s != null) sayfalar[id] = s;
            return s;
        }

        SeePage SayfaZorunlu(int id)
        {
            SeePage s = Sayfa(id);
            if (s == null) throw new InvalidOperationException("sayfa acilamadi: " + id);
            return s;
        }

        static string Metin(Dictionary<string, object> k, string ad)
        {
            object o;
            return k.TryGetValue(ad, out o) && o != null ? Convert.ToString(o) : "";
        }

        static int Sayi(Dictionary<string, object> k, string ad)
        {
            object o;
            if (!k.TryGetValue(ad, out o) || o == null) throw new ArgumentException("eksik alan: " + ad);
            return Convert.ToInt32(o);
        }

        static bool Mantik(Dictionary<string, object> k, string ad, bool varsayilan)
        {
            object o;
            return k.TryGetValue(ad, out o) && o != null ? Convert.ToBoolean(o) : varsayilan;
        }

        static double Ondalik(Dictionary<string, object> k, string ad, double varsayilan)
        {
            object o;
            return k.TryGetValue(ad, out o) && o != null
                ? Convert.ToDouble(o, System.Globalization.CultureInfo.InvariantCulture)
                : varsayilan;
        }

        static readonly object gunlukKilit = new object();

        internal static void Gunluk(string mesaj)
        {
            try
            {
                string klasor = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AktifSeeKopru");
                Directory.CreateDirectory(klasor);
                lock (gunlukKilit)
                {
                    File.AppendAllText(Path.Combine(klasor, "gunluk.txt"),
                        DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + "  " + mesaj + Environment.NewLine,
                        Encoding.UTF8);
                }
            }
            catch { }
        }
    }
}
