<p align="center"><img src="cnccam/gui/assets/pocam.png" width="128" alt="POcam"></p>

# POcam 2.10

Ett CAM-program för 3018 och andra små CNC-fräsar med GRBL. Läs in en ritning (DXF, SVG),
en 3D-modell (STL), en bild eller ett kretskort (Gerber), välj vad som ska fräsas, simulera
och spara G-kod eller skicka den direkt till maskinen.

**Nybörjare? Tryck på den gröna knappen ★ Guide.** Den frågar vad du vill fräsa, vilket
material du har och vilken fräs som sitter i maskinen. Sedan räknar den ut resten.

## Installera

Python behövs inte. Allt följer med i filen.

- **Windows 10 och 11:** kör `POcam-2.10-Windows-installera.exe`. Ingen administratör behövs.
  POcam hamnar i Start-menyn och på skrivbordet, och projektfiler (`.cncp`) öppnas med
  dubbelklick. Filen är inte signerad, så Windows kan visa "Windows skyddade datorn":
  tryck **Mer information** och sedan **Kör ändå**.
- **Ubuntu, Linux Mint, Debian:** dubbelklicka på `pocam_2.10_amd64.deb`, eller kör
  `sudo apt install ./pocam_2.10_amd64.deb`. Kräver Ubuntu 22.04, Mint 21, Debian 12 eller nyare.
- **Annan Linux:** `POcam-2.10-Linux.AppImage` körs direkt utan att installeras. Gör den körbar
  (högerklicka > Egenskaper, eller `chmod +x`) och dubbelklicka.

**Har du 2.8 eller äldre?** På Windows tar installationsprogrammet bort den gamla versionen. På
Linux: kör "Avinstallera POcam" i startmenyn först och svara nej på frågan om inställningarna.
Annars startar menyn den gamla versionen.

**Uppdatera:** kör det nya installationsprogrammet. Inställningar, verktyg, material och maskiner
finns kvar. De ligger i hemkatalogen (`~/.cnccam` och programmets inställningar).

**Avinstallera:** Windows: Inställningar > Appar > POcam. Linux: `sudo apt remove pocam`.

### Installera från zip-filen (med Python)

Du behöver Python 3.10 eller senare ([python.org](https://www.python.org/downloads/);
kryssa i "Add Python to PATH" på Windows). Packa upp zip-filen och kör:

- **Windows:** dubbelklicka på `installera_windows.bat`. POcam installeras i
  `%LOCALAPPDATA%\POcam` (ingen admin behövs) och får genvägar i Start-menyn och på
  skrivbordet. Det syns också under Inställningar > Appar.
- **Linux:** kör `./installera_linux.sh` i en terminal. POcam installeras i
  `~/.local/share/POcam` (ingen sudo behövs), hamnar i startmenyn och på skrivbordet och
  kan startas med kommandot `pocam`.

Första gången hämtas det som behövs, vilket tar några minuter. Efter installationen kan du
ta bort den uppackade mappen.

**Uppdatera:** packa upp den nya versionen och kör installera-skriptet igen. Programmet
byts ut, men dina inställningar, verktyg, material och maskiner finns kvar. De ligger i
hemkatalogen (`~/.cnccam` och programmets inställningar), inte i programmappen.

**Avinstallera:** Windows: Inställningar > Appar > POcam, eller Start-menyn > POcam >
Avinstallera POcam. Linux: "Avinstallera POcam" i startmenyn eller
`~/.local/share/POcam/avinstallera_linux.sh`. Du får frågan om inställningarna också ska
tas bort (standard: nej).

**Utan att installera:** `starta_windows.bat` eller `./starta_linux.sh` kör programmet
direkt ur den uppackade mappen. Prova gärna med filerna i mappen `examples`.

## Så här fräser du en del (utan guiden)

1. **Öppna** och välj en DXF- eller SVG-fil (eller en STL-fil för 3D, se nedan). Ritningen läggs 5 mm in från materialets hörn.
2. **Material**: välj material (trä, plywood, plast, skum, kretskort, aluminium) och ange
   storlek och tjocklek. Matning, varvtal och skärdjup räknas ut automatiskt från materialet.
3. **Markera former** i 2D-vyn: klick, Ctrl-klick för flera, eller dra en ruta.
   Menyn **Markera** har snabbval: bara yttre konturer, bara inre konturer (hål), alla cirklar,
   öppna linjer, liknande som markerade (t.ex. alla hål med samma diameter) och per lager.
   Håll Shift när du väljer för att lägga till i markeringen.
4. Lägg till en bearbetning:
   - **Profil**: skär ut en del (utsida), ett hål (insida) eller gravera (på linjen). Hållflikar håller kvar delen.
   - **Ficka**: fräs bort allt innanför en sluten form. Former inuti blir öar som lämnas kvar.
   - **Borrning**: borrar i mitten av cirklar, med stegborrning för att få bort spånor.
5. Ställ in djup, verktyg och flikar. Tryck **Generera** (Ctrl+R) för att räkna fram banorna.
   Titta i **3D**-fliken.
6. **Simulera** (F5): spela upp fräsningen och se materialet försvinna. Dra i reglaget för att
   spola. Röda prickar betyder att en snabbförflyttning går genom material.
7. **Exportera G-kod**. Använder du flera fräsar blir det en fil per fräs, i ordning.

### 3D-modeller (STL)

Öppna en STL-fil. Modellen läggs mitt på materialet i **1:1**, med exakt de mått den har i
filen. Den skalas aldrig om och plattas aldrig till. Är materialet för litet eller för tunt görs
det större så att modellen ryms (det står i statusraden). Har du tunnare material, ändra
tjockleken under **Material**; då fräses bara den översta delen och 3D-vyn varnar.

STL-filer säger inte vilken enhet de har. Är modellen misstänkt liten (under 3 mm) frågar
POcam om filen är ritad i tum eller meter. Enheten kan också bytas efteråt under
**3D-modell → Filens enhet** (mm, cm, tum, meter).

Under **3D-modell** ändrar du storlek, djup (höjd på reliefen) och vridning. **1:1 (som i
filen)** går tillbaka till originalmåtten. Lägg sedan till:

- **3D grov**: tar snabbt bort det mesta med en planfräs, nivå för nivå, och lämnar 0,3 mm kvar.
- **3D fin**: följer ytan med en kulfräs i täta linjer så att den blir slät. Efter 3D grov går
  den i en passage. Kör du bara 3D fin, sätt ett skärdjup per varv så går den ner stegvis.

**Klicka i modellen (nytt i 2.0).** Gå till 3D-fliken. Dra med musen för att vrida, scrolla
för att zooma. Klicka på det du vill fräsa, så kommer en meny med förslag:

- **I en ficka** (på botten eller väggen): *Ficka 4 mm djup*. Djupet tas exakt ur modellen.
  Öar som står upp i fickan lämnas kvar, och djupare fickor i fickan blir egna nivåer.
- **På ett runt hål**: *Hål Ø 5 mm, 8 mm djupt*. Det borras om du har en fräs med samma
  diameter, annars fräses det i spiral.
- **På en plan yta som når kanten**, t.ex. en avsats: *Plana ner till Z −3 mm runt om*. Fräsen
  går ut över materialets kant så att ingen list blir kvar.
- **På en ytterkant**: *Profil längs kanten* till kantens fot, eller *Skär ut delen* med
  hållflikar om kanten går genom hela modellen.
- **Lägg den här ytan uppåt / nedåt mot bordet**: vänd modellen så att rätt sida fräses.
  Knapparna ovanför vyn vänder, tippar och vrider modellen, och visar den uppifrån, framifrån
  eller från sidan.

Under vyn står Z under musen hela tiden, och om modellen är **1:1** (grön: Z i fräsen = Z i
STL-filen). Är den skalad blir texten orange; tryck **Gör 1:1** för att få tillbaka de riktiga
måtten. Menyn visar också Z i STL-filens egna koordinater, så att du kan jämföra med CAD-programmet.

### Bilder: relief, litofan och loggor

Öppna en bild (PNG, JPG, BMP, GIF, TIFF eller WebP), eller välj **En bild** i guiden.
Programmet frågar vad bilden ska bli:

- **Relief**: ljust blir högt och mörkt djupt (eller tvärtom). Bilden blir en 3D-modell
  (`bild_relief.stl` bredvid bilden) som fräses med **3D grov** och **3D fin**.
- **Litofan**: en tunn skiva som visar bilden när ljus lyser igenom. Mörkt blir tjockt,
  ljust tunt (minst 0,8 mm). Materialet ställs in på litofanens tjocklek; använd ljus akryl
  eller Corian och en liten kulfräs.
- **Konturer**: de mörka delarna blir slutna konturer (`bild_konturer.dxf`) för V-carve,
  ficka eller profil. Tröskeln väljs automatiskt och kan ändras med reglaget; förhandsbilden
  visar exakt vad som blir konturer.

### Enkelt och avancerat läge

Som standard visas bara det viktigaste: verktyg, former, djup, hållflikar, in-/utkörning och hörnfrigång. Bocka i
**Visa avancerade inställningar** för matning, varvtal, riktning, sidsteg med mera.

**Nollpunkt:** väljs under *Material och maskin*. Klicka på en av nio punkter på materialet:
de fyra hörnen, mitt på någon av de fyra kanterna eller mitten. Med *Förskjut nollpunkten* kan
den flyttas några mm från punkten (t.ex. när hörnet är skadat eller sitter under ett spännjärn). Z på ovansidan eller undersidan (offerskivan). Standard är nedre vänstra
hörnet och ovansidan. Nollpunkten visas som en vit prick i 2D-vyn. Kör maskinen dit och
nollställ X, Y och Z innan du startar G-koden.

**Ordning:** lägg hål och fickor före utskärningen, så att delen sitter fast medan de fräses.

## Funktioner

Nytt i 2.10:

- **Frigång för colleten.** Går fräsen så djupt att spännhylsan (colleten) skulle slå i material
  utanför delen, fräses det materialet ner först. Det görs med samma fräs i början av samma
  bearbetning, bara så djupt och brett som behövs. Gäller 3D grov, 3D fin, profil, ficka och Runt om.
- Delen är 3D-modellen, formerna med en profil på utsidan och allt annat som är ritat. Den rörs
  aldrig. Tar colleten i själva delen får du en varning: dra ut fräsen mer eller ta en längre fräs.
- Mått på collet och utstick tas från verktygsbiblioteket, så kontrollera att de stämmer med din fräs.
  Funktionen är på från början. Stäng av den per bearbetning med **Frigång för collet** under
  *Visa avancerade inställningar*.

Nytt i 2.9.1:

- **Mindre hack i spillet vid profilfräsning.** Bågen för mjuk in- och utkörning är nu halva
  fräsens diameter i stället för hela, om du inte själv har valt en bågradie.
- **Bågen stannar alltid inom materialet.** Får den inte plats mot kanten görs den mindre eller
  läggs på en annan sida av delen. Går inte det heller går fräsen ner som vanligt, och du får en
  varning. Förr kunde bågen gå ut genom kanten, där ett spännjärn kan sitta.

Nytt i 2.9:

- **Installationsprogram för Windows och Linux.** Du behöver inte installera Python.
- **Automatisk sparning.** Osparat arbete skrivs till `~/.cnccam/autosave` några sekunder efter
  varje ändring. Kraschar programmet eller datorn frågar nästa start om du vill ta tillbaka det.
  Din egen projektfil ändras bara när du trycker Spara.
- **Placera delar tätt** (Ctrl+D, eller Projekt-menyn). Välj hur många du vill ha av varje del,
  eller fyll hela materialet. Delarna vrids och läggs så att lite material går åt, och håller
  avstånd till spännjärn och styrhål. Fickor, hål, profiler och hållflikar följer med till alla
  kopior. Avståndet räknas ut från fräsen. Gäller ritningar, texter och figurer, inte STL.

Nytt i 2.8 (snabbare och snyggare simulering):

- **Laddar direkt.** Materialet visas på en gång och fräses fram medan du tittar, i stället
  för att programmet står still. Du kan trycka Spela eller spola under tiden.
- **Två till tio gånger snabbare uträkning.** Många rörelser räknas på en gång. Varningarna för krock,
  skaft, spännhylsa och inskärning är desamma som förut.
- **Slätare yta.** Runt om och tvåsidig fräsning visade förut runda former som små trappsteg.
- **Rätt material.** Trä har ådring, aluminium och mässing blänker, plast är blank och på
  kretskort syns glasfibern under kopparen. Egna material får sin egen färg.
- **Ljus och skugga.** Fickor och hörn är mörkare, materialet är ett helt block på ett bord
  och genomfrästa hål är riktiga hål. Fräsen har spår, skaft och spännhylsa i metall.

Nytt i 2.7 (hela koden genomgången, över 30 rättningar):

*Säkerhet vid maskinen*
- **Två spännjärn i samma rörelse:** fräsen gick ner i rörelsens början och tillbaka genom det
  första spännjärnet. Nu går den ner mellan dem.
- **Verktygsbyte med höga spännjärn:** resan till bytesplatsen går över spännjärnen. Det gör
  också *Åk till X0 Y0*.
- **Startar GRBL om mitt i ett jobb** (strömavbrott, störning) stoppas sändningen med ett larm.
  Förr skickades resten av programmet till en maskin som tappat nollpunkten.
- **Stoppa pausar maskinen direkt**, medan frågan visas.
- **Rätt jobb skickas:** bara ibockade bearbetningar, nyss ändrade banor räknas om, en öppnad
  G-kodsfil ligger kvar när man ansluter och listan byts inte medan ett jobb körs.

*Banor och G-kod*
- Hål som är nästan lika stora som fräsen borras (de hoppades över utan varning).
- Fickor och 3D grov med sidsteg över halva fräsen lämnar ingen ås i mitten.
- En ny 3D-modell kan inte få den förra modellens höjdkarta.
- Låga matningar avrundas rätt (15 mm/min blev 20).
- Varningar när startdjupet är djupare än djupet och när öppna linjer ska borras.
- Färdig G-kod: G10, verktygsbyten med G43 på samma rad, borrcykler som börjar under R, och
  start mitt i en båge med *Starta från rad*.
- DXF: speglade cirklar, block i block, block i rader och kolumner, och fler enheter. Ritningar
  med många lösa streck öppnas mycket snabbare.

*Spara och öppna*
- **Frågan Spara / Spara inte / Avbryt** kommer när man stänger eller byter projekt, men bara om
  något är osparat.
- Filer skrivs helt eller inte alls, så ett avbrott förstör inte projektet. Ett trasigt
  verktygsbibliotek sparas som `.bak` innan det ersätts.
- Guiden rör inte det öppna projektet förrän den nya filen är inläst, och Spara skriver sedan
  inte över det gamla projektets fil.
- Projekt från nyare versioner går att öppna.

Nytt i 2.6.6 (Runt om):
- **En profil runt figuren skär inte längre av hållpinnarna.** Profilen följer modellens
  kontur uppifrån och gick därför rakt igenom pinnarna. Figuren lossnade och försvann i
  simuleringen (och skulle ha lossnat i maskinen). Nu lyfts profilen över pinnarna, som över en
  hållflik, och en rad i bearbetningen säger det. Oftast behövs ingen profil vid Runt om:
  3D grov och 3D fin fräser redan fram figuren från alla sidor.

Nytt i 2.6.5 (Runt om):
- **Pinnen når alltid figuren.** Med *Från modellens högsta och lägsta punkt* sattes pinnen
  mitt i allt som stack ut i änden. Hade änden två spetsar, t.ex. ett öra uppe och en tass
  nere, hamnade pinnen mitt emellan, i luften, och nådde aldrig figuren. Nu går pinnen till
  den spets som sticker ut längst och sätts mitt i just den.

Nytt i 2.6.4 (Runt om):
- **Pinnarna kan sitta i modellens högsta och lägsta punkt.** Under **Runt om** finns valet
  *Pinnarna sitter*: *Längs stångens mittlinje* (som förut, standard) eller *Från modellens
  högsta och lägsta punkt*. Då går en pinne i varje ände, från där modellen sticker ut längst
  (t.ex. öronen på en figur) rakt ut till stångens ände. Pinnarna fäster i spetsarna, så det
  blir mindre att putsa på själva figuren.

Nytt i 2.6.3 (Runt om):
- **Hållpinnen syns igen och ändarna blir rena.** Banorna fräste förr bara en fräsradie runt
  modellen. Var modellens ände tjock växte den ihop med stångens ände, pinnen syntes inte och
  tunna bitar hängde kvar. Nu fräses hela stångens tvärsnitt bort från modellens ändar och
  1 mm till, så att bara delen, den 4 mm stora hållpinnen och stångens ändar blir kvar.

Nytt i 2.6.2 (Runt om):
- **Lösa bitar faller bort i simuleringen.** Material som fräsen skurit loss från stången, så
  att det inte längre sitter ihop med någon av ändarna där stången är fastspänd, hängde förr
  kvar i luften. Nu tas det bort när stången vrids till nästa vy och när simuleringen står
  still. Bitar som fortfarande sitter fast i ändarna är riktigt material och står kvar.

Nytt i 2.6.1 (Runt om med en hög figur):
- **Vrid modellen runt X, Y och Z under Runt om.** Hållarna sitter alltid i stångens ändar (X).
  En figur som står upp fick därför hållarna på sina sidor, och stångens sidor stod kvar som
  plattor i simuleringen. Nu finns **Vrid modellen** med X, Y och Z i grader (pilarna tar 90°
  åt gången, men du kan skriva vilken vinkel som helst) och knappen **Längsta sidan längs
  stången**, som lägger ner en hög figur så att hållarna sitter i dess topp och botten.
- **Det görs automatiskt** när du slår på Runt om, och stångens mått anpassas efter hur
  modellen kommer att ligga. Ligger modellen ändå på tvären visas en varning, både i
  Runt om-rutan och efter Generera.

Nytt i 2.6 (skär ut delar som ligger tätt, t.ex. bokstäver):
- **Fräs mellanrummen med en mindre fräs.** Ligger delar i en profil (utsida) närmare varandra
  än fräsens diameter fräses de ut tillsammans, annars skulle fräsen skära i grannen. En fräs kan
  aldrig gå in i ett mellanrum som är smalare än sin diameter, så mellanrummet blev kvar. Nu finns
  knappen **Fräs mellanrummen med en mindre fräs…** under varningen. Den lägger till profilen
  *Mellanrum* direkt efter, med en mindre planfräs ur verktygsbiblioteket (POcam föreslår den
  största som ryms i det smalaste mellanrummet) och *Restmaterial efter* den stora fräsen. Den
  följer varje dels kontur, men bara där material står kvar mellan delarna (och i hål som den
  stora fräsen inte kom in i), så den går fort. Varje bit börjar ute i spåret som den stora fräsen
  redan rensat, och mellan mellanrummen går fräsen genom spåret i stället för att lyfta. Med hållflikar får varje mellanrum en flik, så att
  delarna hänger kvar tills du bryter loss dem. Varningen försvinner när mellanrummen fräses.
  G-koden får ett verktygsbyte mellan profilerna. Finns ingen mindre fräs säger POcam det.
- **Restmaterial efter** finns nu även för profiler (avancerat läge).

Nytt i 2.5.1 (välj om materialet följer STL-modellen):
- **Anpassa storleken efter STL-modellen.** Under *Maskin och material* finns en kryssruta
  under materialets storlek. På (standard): när du läser in en STL får materialet modellens
  storlek plus 5 mm runt om, och modellens höjd som tjocklek. Av: materialet behåller
  storleken du har ställt in, och görs bara större om modellen inte ryms i 1:1. Valet sparas
  i programmet och gäller tills du ändrar det.

Nytt i 2.5 (kontroll före körning, hållflikar, planfräsning och smart matning):
- **Kontroll före körning.** Innan G-koden sparas eller skickas letar POcam efter det som kan
  förstöra delen eller maskinen: banan når utanför arbetsområdet (3018: 300 × 180 mm, ställs in
  under CNC-fräs), fräsen eller chucken går in i ett spännjärn, Z-axeln räcker inte, en profil
  skärs igenom utan hållflikar, fräsen går djupt ner i offerskivan, matningen är högre än
  maskinens maxfart, och varningarna från banberäkningen. Är allt bra står det bara i
  statusraden; annars visas en lista med *Avbryt* och *Spara G-kod* (eller *Öppna Skicka*).
  Anger du var nollpunkten ligger på maskinen (mm från främre vänstra ändläget) kontrolleras
  varje rörelse åt alla håll. Kör kontrollen när som helst med *Maskin → Kontroll före körning*
  (F6). Den kan stängas av i fönstret.
- **Hållflikar syns i ritningen.** Varje flik visas som en orange, randig bro där materialet står
  kvar, för alla profiler. Flikbredd och flikhöjd syns nu även i enkelt läge, och det nya
  **Flikavstånd** ger minst en flik per så många mm längs konturen, så att stora delar får fler
  flikar än små.
- **Planfräsa offerskivan med ett klick.** *Maskin → Planfräsa offerskivan* gör en fristående
  fil som fräser offerskivan plan i sicksack med ett varv runt kanten. Den är ifylld med så stor
  yta som ryms, den största planfräsen och 0,3 mm djup, visar tiden och kan sparas eller skickas
  direkt till maskinen.
- **Fler material och smart matning.** Nya material: Hårt trä, Mjuk plast (HDPE) och Mässing.
  När maskinen inte hinner mata så fort som spånan kräver sänks varvtalet för plast och metall
  (ner till materialets *lägsta varvtal*), så att fräsen skär i stället för att gnida och smälta.
  Akryl, HDPE och aluminium ger ett råd om enskärsfräs. Den nya **Materialguiden** (knappen
  *Skärdata* bredvid materialet) visar varvtal, matning, nedmatning, skärdjup och spåna för alla
  fräsar, med råd, och kan byta material i hela projektet.

Nytt i 2.4.4 (materialet följer STL-modellen):
- **Materialet får modellens storlek.** När du läser in en STL blir materialet nu lika stort
  som modellen, med 5 mm runt om i X och Y och modellens höjd som tjocklek (avrundat uppåt
  till 0,5 mm). Förut gjordes materialet bara större, aldrig mindre, så det kunde bli kvar i en
  storlek från en tidigare fil eller från standardmaterialet. Samma sak när du byter enhet på
  modellen (t.ex. tum till mm). Vill du ha ett annat mått ändrar du materialet efteråt som
  vanligt; modellen ligger kvar i 1:1 mitt på materialet.

Nytt i 2.4.3 (kvalitet: profiler, borrning och simulering):
- **Skaftet i djupa profiler.** Går en profil djupare än fräsens skärlängd, och skaftet är
  tjockare än skäret (t.ex. 2 mm-fräsen med 8 mm skär och 3,175 mm skaft i 10 mm material),
  fräses spåret nu bredare upptill på spillsidan. Skaftet gnider då inte längre mot
  spillmaterialet. Mot delens egen kant går det inte att undvika med en sådan fräs, så
  varningen säger hur mycket det gäller och vilken fräs i biblioteket som når hela djupet.
- **Rätt fräs för utskärningen.** Guiden och en ny Profil (Utsida/Insida genom materialet)
  väljer en fräs vars skär räcker hela djupet, om den du valt inte gör det. Med 2 mm-fräsen i
  10 mm material skärs delen alltså ut med 3,175 mm-fräsen (12 mm skär), medan 2 mm-fräsen
  gör 3D-fräsningen. Du kan fortfarande byta fräs i bearbetningen.
- **Hål i en del med Utsida.** Markerar du en del och dess hål och väljer Utsida fräses hålen
  nu på sin insida. Förut fräste profilen utanför hålets kant, rakt in i delen.
- **Delar som ligger för nära varandra.** Är mellanrummet mindre än fräsen fräses delarna ut
  tillsammans, och du får en varning. Förut skar fräsen in i grannen.
- **Hållflikar:** börjar ett varv på en flik går fräsen inte längre snabbt ner i fliken.
- **Borrning:** varning när ett hål är mindre än fräsen (hålet blir lika stort som fräsen).
- **Simuleringen** av ramper nedåt med planfräs är exakt: ingen kil blir kvar bakom fräsen,
  och lyftet efteråt visas inte som en krock.
- Granskat med ca 1 800 slumpade profiler, fickor och borrningar som körts genom
  simuleringen och G-kodkontrollen, och 13 nya tester.

Nytt i 2.4.2 (laddningsindikator):
- **Snurran visar när POcam arbetar.** En snurrande ring längst ned till höger i
  statusraden, med text om vad som pågår: *Läser in kupol.stl …*, *Förbereder 3D-modellen …*,
  *Öppnar projektet …*, *Förbereder simuleringen …*, *Sparar G-koden …* och så vidare.
  Muspekaren blir ett timglas medan det pågår.
- **Generera-knappen snurrar** medan banorna räknas (knappen heter då *Räknar*), och
  förloppsmätaren bredvid snurran visar hur långt det kommit.
- **Guiden har en egen snurra** nere vid knapparna. När du trycker *Skapa fräsbanor ✓* visar
  den vad som räknas och hur långt det kommit (t.ex. *3D grovfräsning (1 av 3) – 9 %*), och
  knappen **Avbryt beräkningen** stoppar den (du stannar då kvar på sidan). Esc gör samma sak.
- Även klick i 3D-modellen (ficka, hål eller yta) visar snurran medan ytan analyseras.

Nytt i 2.4.1 (rättat i 3D-fräsningen):
- **Inget spår mellan delarna.** När en 3D-modell har flera delar (t.ex. en platta och en
  cylinder bredvid) kunde finfräsningens höjdkurvor åka från den ena delen till den andra
  nere på djupet, och skar då ett spår genom materialet som står kvar mellan dem. Nu räknas
  materialet utanför området runt modellen som orört, och fräsen lyfter över det.
- **Skaftet gnider inte mot väggarna.** Är banan djupare än fräsens skärlängd och skaftet
  tjockare än skäret (t.ex. 2 mm-fräs med 3,175 mm skaft och 8 mm skär i 10 mm material) går
  3D-banorna inte längre så djupt intill höga väggar att skaftet tar i. Området runt modellen
  görs lite bredare upptill så att skaftet får plats, och en varning säger hur mycket som
  blir kvar längst ner och vilken skärlängd som behövs.
- **Hål i modellen fräses ut.** Hålet mitt i en ring räknades som "utanför modellen", och en
  pelare blev stående i mitten. Nu fräses hål som allt annat inom modellens kontur.

Nytt i 2.4 (ångra, färdig G-kod, ändra under körning och finare 3D-finish):
- **Ångra och gör om** (*Redigera › Ångra*, **Ctrl+Z**, och *Gör om*, **Ctrl+Y** eller
  Ctrl+Shift+Z). Allt som sparas i projektet går att ångra: bearbetningar och deras värden,
  texter och ritade figurer, flyttningar och vridningar, material, nollpunkt, spännjärn,
  flikar och 3D-modellens läge. Upp till 100 steg. Historiken börjar om när en ny fil eller
  ett projekt öppnas.
- **Öppna färdig G-kod** (*Arkiv › Öppna G-kod*, **Ctrl+Shift+O**, eller Öppna med en
  `.nc`/`.gcode`/`.ngc`/`.tap`-fil) från POcam eller andra program (Fusion 360, Estlcam,
  Carbide Create, Easel, FreeCAD …). Ett eget fönster visar storlek, djup, körtid och
  verktyg, och simulerar fräsningen i 3D. Bågar (G2/G3 med I/J eller R, även spiraler), tum
  (G20), relativa koordinater (G91) och borrcykler (G81, G82, G83, G73) förstås. Välj vilken
  fräs i biblioteket som motsvarar T1, T2 … (gissas från filens kommentarer, t.ex.
  `(T1 D=3.175)`), och om filens Z0 är materialets ovansida eller undersida.
- **Skicka färdig G-kod till GRBL**: knappen *Skicka till maskinen* gör om filen så att GRBL
  1.1 kan köra den. Borrcykler skrivs som vanliga G0/G1, koder som GRBL saknar (G43, G64,
  G40 …) tas bort, och filen delas vid varje verktygsbyte (M6) i ett jobb per verktyg, med
  säker höjd och spindelstart först i varje del. Mellan jobben byter du fräs och mäter Z
  som vanligt. *Spara för GRBL* sparar de omgjorda filerna.
- **Ändra matning, varvtal och snabbrörelser under körning** (Skicka › *Under körning*):
  matning och varvtal −10, −1, +1, +10 % eller tillbaka till 100 %, snabbrörelser 25, 50
  eller 100 %. Det skickas direkt till GRBL (overrides i GRBL 1.1) och gäller bara den
  körningen. Aktuella procent visas, i orange när de inte är 100 %.
- **Starta från rad** (Skicka): fortsätt ett avbrutet jobb efter stopp, larm, nödstopp,
  bruten fräs eller en USB-kabel som lossnat. Programmet kommer ihåg ungefär var det var
  (lite före, eftersom GRBL har ett 15-tal rader i kö) och föreslår den raden. Före raden
  skrivs läget som gällde där (mm/tum, absolut/relativ, matning, spindel och varvtal), fräsen
  åker upp till säker höjd, till rätt X och Y och går ner med matning.
- **Penselbana** (3D finfräsning, Riktning *Penselbana*): fräsen följer inre hörn och dalar,
  där den nuddar två ytor samtidigt och vanliga linjer lämnar en kam. Lägg den efter en
  vanlig finfräsning, gärna med samma eller en mindre kulfräs.
- **Jämn yta** (3D finfräsning, Riktning *Jämn yta*): som *Linjer + höjdkurvor*, men
  sluttningar som lutar i Y-led (där linjerna längs X hamnar längre isär längs ytan) får
  också linjer längs Y. Kammarna på sluttningarna blir ca en tredjedel lägre.
- **Låtsas-CNC:n** förstår fler koder som GRBL har (G20, G28, G80, G92 m.fl.), bågar med R
  och overrides (matning, varvtal, snabbrörelser).

Nytt i 2.3.12 (kortare och snabbare banor):
- **Fickor fräses en gren i taget.** När en ficka delar sig (runt öar, i en hantel- eller
  hjärtform) gjordes förr varje ring i alla grenar innan nästa ring, och fräsen hoppade fram och
  tillbaka. Nu görs en gren klar inifrån och ut innan nästa. Hjärtat: 7 % kortare tid och 70 %
  mindre snabbrörelser. Gäller även *Rensa koppar* (12 % fortare) och 3D grovfräsning.
- **Restmaterial: ett hörn i taget.** Förr åkte fräsen runt till alla hörn en gång per djup.
  Nu görs varje hörn klart på alla djup, i kortaste ordning, och fräsen går tillbaka i sitt eget
  spår i stället för att lyfta när det går fortare. Ca 60 % kortare tid.
- **Profil och gravyr börjar där det är närmast.** Ordningen räknas på punkten där fräsen
  verkligen går in (inte formens mitt), och öppna linjer fräses från den ände som är närmast.
- **Isolering (kretskort) lyfter inte mellan varven** runt samma kopparbit: fräsen matas över
  på djupet när vägen inte kommer närmare kopparen än spårets halva bredd. Ca 13 % fortare.
- **Borrning: små och stora hål i en gemensam ordning** (förr alla små först och sedan tillbaka
  för de stora).
- **Nästa bearbetning börjar där förra slutade** (samma fräs och sida), i stället för att börja
  med det som ligger närmast nollpunkten.
- **Hållflikarna blir kvar även med 3D-fräsning.** När 3D grov/fin fräste runt en modell som
  är lika djup som materialet gick fräsen ner till botten precis där profilens flikar skulle stå,
  så delen satt inte fast (flikarna fanns i profilen men materialet var redan borta). Nu går
  3D-banorna över flikarna, upp till flikens ovansida.
- 3D grov: små områden bredvid varandra på samma nivå nås med matning i stället för lyft när
  vägen är fri och det går fortare.
- Det som fräses är detsamma som förut (kontrollerat med simuleringen); bara ordningen och
  förflyttningarna har ändrats. Hållflikarna kan hamna på ett annat ställe längs konturen,
  eftersom fräsen kan gå in på ett annat ställe.

Nytt i 2.3.11 (snabbare 3D finfräsning vid kanter):
- **Linjer + höjdkurvor går inte längre upp och ner för lodräta kanter.** Vid en helt lodrät
  vägg (t.ex. modellens ytterkant) klättrade varje linje upp till krönet och ner igen, och
  Z-axeln är långsam. Nu slutar linjerna vid väggens fot och höjdkurvorna tar väggen, som det var
  tänkt. Samma resultat, kortare tid (ca 20 % på en enkel kloss).

Nytt i 2.3.10 (rättning):
- **Ingen krasch när du ritar en figur** (rektangel, cirkel, linje …) medan ett spännjärn är
  markerat. Programmet stängdes då med `Windows fatal exception: code 0xc0000374`. Ritningen
  byggdes om på ett sätt som raderade spännjärnets handtag två gånger. Nu tas objekten bort ett i
  taget så att de bara raderas en gång.

Nytt i 2.3.9 (rättning):
- **Ingen varning i konsolen** (`RuntimeWarning: invalid value encountered in divide` från
  pyqtgraph) när simuleringen visar verktyget. Verktygets 3D-form hade trianglar utan yta vid
  spetsen (kulfräs och V-fräs utan spetsbredd), som gav ogiltiga normaler. De tas nu bort och
  normalerna räknas säkert. Utseendet är detsamma.

Nytt i 2.3.8 (slimmare och modernare utseende):
- **Ett gemensamt, tätare tema** för ljust och mörkt läge: tunnare ramar, mindre ikoner (20 px i
  verktygsfältet, 16 px i ritverktygen och flikarna), jämna marginaler och samma stil på knappar,
  listor, menyer, rullningslister och statusraden i båda teman. Stilen gäller nu i hela programmet,
  även i dialoger och filval.
- **Lägg till-knapparna** i vänsterpanelen är låga, med ikonen bredvid texten, så att mer av
  inställningarna syns utan att rulla.
- **Ritverktygen** i ritningen anpassar sig till bredden: först döljs texten på vyknapparna, sedan
  på alla (texten finns kvar som verktygstips), så att inget hamnar utanför kanten.
- **Verktygsfältet** fyller hela bredden igen när fönstret är brett (Språk och Hjälp längst till höger).
- **Guiden** har samma stil: lägre kort, mindre rubriker och tunnare ramar, och följer temat.

Nytt i 2.3.7 (chuckens mått):
- **Chuckens diameter och längd** ställs in per verktyg i verktygsbiblioteket (under *Mått*).
  Standard är ER11: 16 mm diameter och 14 mm lång. Har du ER16 eller en annan chuck: ange dess mått.
- Banorna håller **chucken** (med den inställda diametern) borta från spännjärnen när den kommer
  ner i spännjärnens höjd, och simuleringen varnar när chucken tar i ett spännjärn eller i
  materialet. Ovanför chucken räknas också med chuckens diameter (på den säkra sidan).
- Simuleringen och bilden av verktyget visar chucken med de inställda måtten.

Nytt i 2.3.6 (ta tag i spännjärnen):
- **Ta tag och flytta direkt**: musen blir en hand över ett spännjärn, och ett drag flyttar
  det, även medan du placerar spännjärn (tidigare lade klicket dit ett nytt ovanpå).
- **Dra i kanter och hörn** för att ändra bredd och djup (0,1 mm steg, minst 1 mm). Pilarna
  visar var du tar tag, och ett markerat spännjärn får vita handtag i hörnen och på kanterna.
  Spännjärnet får då eget mått men behåller namnet.

Nytt i 2.3.5 (klampbibliotek med flyttbara spännjärn):
- **Klampbibliotek** (*Projekt › Klampbibliotek …*, eller i menyn under knappen **Spännjärn**):
  klamptyper med namn, **bredd (X), djup (Y) och höjd** över materialet, som verktygs- och
  materialbiblioteket. Fyra inbyggda typer (3018-klammer, långt spännjärn, låg klammer /
  skruvhuvud, skruvstyckets käft) som kan ändras, och egna typer med *Ny* eller *Klona*.
  Sparas i `~/.cnccam/clamps.json`.
- **Välj en typ och klicka där den sitter.** Knappen **Spännjärn** i ritningen har en meny med
  typerna. En skugga med typens mått följer musen, klick lägger dit ett spännjärn (flera klick
  ger flera), **R** vrider 90°, **Esc** avslutar. *Rita eget* (dra från hörn till hörn) finns kvar.
- **Dra spännjärnen dit du vill** med vänster musknapp (0,1 mm steg). Ett klickat spännjärn
  blir markerat: **R** vrider det 90° runt mitten och **Delete** tar bort det.
- **Spännjärnlistan** (dubbelklicka på ett spännjärn eller *Projekt › Spännjärn …*) har en
  kolumn **Klamptyp**: byter du typ får spännjärnet typens mått med samma mitt. Ändrar du ett
  mått för hand blir det *Eget mått*. Knapparna *Lägg till* (av vald typ), *Vrid 90°* och
  *Duplicera* är nya.
- Ändrar du en typ i biblioteket får spännjärnen av den typen i projektet de nya måtten (samma
  mitt, samma vridning). Typ och namn sparas med spännjärnen i projektfilen, så projektet
  fungerar även på en dator utan typen.
- Esc avbryter nu ritandet av linje/rektangel/cirkel även när något är markerat.

Nytt i 2.3.4 (verktygshuvudet undviker spännjärnen):
- **Alla banor går runt spännjärnen**, inte bara fickorna: profiler, borrning, V-carve, fasning,
  3D grov och 3D fin. Där en bana skulle gå in i ett spännjärn (eller närmare än avståndet i
  sidled) lyfts fräsen över spännjärnet, går i sidled där uppe och ner igen på andra sidan.
  Den biten fräses inte, och bearbetningen får en varning om det. Tidigare kom bara en
  KROCK-varning och banan gick rakt igenom.
- **Hela verktygshuvudet räknas**: går fräsen så djupt att spännhylsan (ER11-muttern, ca 16 mm)
  eller skaftet kommer ner i spännjärnets höjd, håller banan avståndet från hylsan i stället för
  från fräsen. Det beror på verktygets *utstick* och *skärlängd* i verktygsbiblioteket.
- **Simuleringen visar krockar med spännjärn**: kommer fräsen, skaftet eller spännhylsan in i
  ett spännjärn blir det röda prickar och en KROCK-rad under simuleringen.
- På sida 2 vid tvåsidig fräsning flyttas inte banorna (spännjärnen sitter då någon annanstans),
  där kommer bara varningen som förut.

Nytt i 2.3.3 (nollpunkt var som helst):
- Nollpunkten X/Y väljs genom att klicka på en bild av materialet: fyra hörn, **mitt på
  vänster, höger, främre eller bakre kant**, eller mitten.
- **Förskjut nollpunkten** X/Y i mm från den valda punkten. G-koden, 2D-/3D-vyn, touch plate
  och *Sätt X och Y* följer med. Vid en kantmitt visar *Sätt X och Y* vilken kant som ska
  nuddas och att den andra axeln sätts mitt emellan två kanter.
- G-kodens huvud skriver nollpunkten på två rader, så att inget kapas.

Nytt i 2.3.1 och 2.3.2 (modellen på materialets botten):

- **Lägg på botten** i dialogen *3D-modell*: modellens undersida läggs på materialets undersida
  (Avstånd från ovansidan = tjocklek − modellens höjd). **Lägg överst** ställer tillbaka till 0.
  Dialogen visar hur mycket material som blir kvar under modellen och varnar om modellen
  hamnar under botten. Fräsningen runt modellen går då ner till botten, så ha en offerskiva.
- Samma val finns när du klickar på modellen i 3D-vyn: **Lägg modellen på materialets botten**
  och **Lägg modellen överst i materialet** (2.3.2).

Nytt i 2.3 (rena kanter, tajta hörn och spännjärn):
- **Mjuk in- och utkörning (båge) på profiler.** Fräsen går ner en bit ut i spillmaterialet och
  glider in mot konturen i en kvartsbåge som möter väggen tangentiellt, och ut i en båge när
  varvet är klart. Då blir det inget märke på kanten där fräsen gick ner. Med *Rampa ner* på
  går nedgången längs bågen. Nya profiler har det påslaget; det finns i enkelt läge som
  *In-/utkörning*, och bågens radie ställs in i avancerat läge (*Automatiskt* = halva
  fräsens diameter, 2.9.1). Gäller utsida och insida. Får bågen inte plats (t.ex. i ett litet hål) görs den
  mindre, eller så går fräsen ner som vanligt och du får en varning. Bågen läggs mitt på en
  rak sida och aldrig på en hållflik.
- **Hörnfrigång (dogbone/T-bone)** för fickor och profiler. En rund fräs lämnar alltid en radie
  i innerhörnen; med hörnfrigång fräses en liten urgröpning så att en fyrkantig del (tapp,
  hylla, lock) går ända in. *Dogbone* går diagonalt in i hörnet, *T-bone* rakt ut i änden
  (längs den längre sidan) så att långsidorna förblir raka. Bara riktiga hörn (skarpare än
  135°) får frigång, inte cirklar och bågar. På en profil på utsidan får delens inåtgående
  hörn frigång. Fungerar med vanlig strategi (inte adaptiv eller restmaterial).
- **Spännjärn som hinder.** Rita ut var spännjärnen sitter med knappen **Spännjärn** i
  ritningen (dra från hörn till hörn), eller under *Projekt › Spännjärn …*. Dubbelklicka på
  ett spännjärn för att ändra mått och höjd eller ta bort det. Sedan
  - håller fickorna avståndet till dem i sidled (standard 3 mm från fräsens kant),
  - lyfts förflyttningar som annars skulle gå genom eller nära ett spännjärn till
    spännjärnets höjd + 3 mm, även mellan bearbetningarna, i början av G-koden och på väg hem,
  - lyfts alla banor över spännjärnen där de annars skulle gå in i dem (från 2.3.4, se ovan),
  - syns spännjärnen som orange klossar i simuleringen, och krockar med dem visas som röda
    prickar.

  Spännjärnen räknas i materialets koordinater (nedre vänstra hörnet = 0, 0) och sparas i
  projektet. De gäller inte för Runt om.

Nytt i 2.2 (inget gammalt ligger kvar i vyn):
- **En ny fil ersätter den gamla helt.** Förut låg den gamla filen kvar när man öppnade en ny:
  öppnade man en ritning efter en STL syntes STL:ens former, gråskalebild, fickor och banor
  fortfarande under den nya ritningen (och tvärtom). Nu tas den gamla filens former, 3D-bild,
  bearbetningar och banor bort, precis som med Rensa fil. Egna texter och figurer och deras
  bearbetningar är kvar och pekar på rätt former.
- **Nytt projekt, Öppna projekt och kretskort börjar rent**: inga banor, varningar eller
  simulering från förra projektet. Pågår en beräkning när du byter projekt kastas resultatet i
  stället för att dyka upp i det nya projektet.
- **Ritningsvyn glömmer halvfärdiga drag** (flytta, rita en figur) när den byggs om, och ritar
  om hela fönstret varje gång, så att inga rester blir kvar på skärmen.
- **Uppdatera vy** (knappen *Uppdatera* i ritningsfönstret, Visa-menyn eller **Ctrl+F5**)
  bygger om allt som visas från projektet: ritningen, 3D-bilden, banorna, 3D-vyn och
  simuleringen. Banor för bearbetningar som inte finns längre tas bort. Använd den om något
  ser fel ut. (F5 är fortfarande Simulera.)

Nytt i 2.1 (rensa filen, STL i 1:1):
- **Rensa fil** (verktygsfältet, Arkiv-menyn eller Ctrl+W) tar bort den inlästa filen (STL,
  ritning, bild eller kretskort) så att du kan börja om utan att starta om programmet.
  Material, maskin, verktyg, egna texter och figurer är kvar. Bearbetningar som bara hörde till
  filen tas bort; bearbetningar på texterna är kvar.
- **STL i 1:1 direkt.** Förut gjordes en modell som var större än materialet mindre när den
  lästes in, och guiden plattade till höjden så att den fick plats i materialets tjocklek. Nu
  behåller modellen sina mått, och materialet görs större i stället. Guiden visar en varning om
  modellen är djupare än materialet du angett, men plattar inte till den.
- **Enhet för STL**: fråga om tum eller meter när en modell är misstänkt liten, och val av enhet
  under 3D-modell. Enheten sparas i projektet.
- **Varning om modellen är större än maskinens arbetsområde.**
- **Passa in i materialet** under 3D-modell skalar lika mycket åt alla håll (höjden plattas inte
  längre till).

Nytt i 2.0 (klicka i STL-modellen, Z som i verkligheten):
- **Klicka i 3D-modellen** och få en bearbetning med modellens egna mått: ficka (med öar och
  djupare nivåer), hål (borrning eller spiral), planing ner till en avsats, profil längs en
  kant eller utskärning. Djupen räknas exakt ur trianglarna, inte ur en höjdkarta: en ficka som
  är 4,00 mm djup i STL-filen fräses till Z −4,000. Formerna läggs som egna objekt i ritningen
  (lager *STL klick*) och följer med när du flyttar eller vrider allt.
- **Vänd modellen fritt**: klicka på en yta och välj *Lägg den här ytan uppåt* eller *nedåt mot
  bordet*, eller använd knapparna Vänd, Tippa framåt, Tippa åt sidan och Vrid 90°. Vridningen
  sparas i projektet.
- **Färdiga vyer** (Uppifrån, Framifrån, Från höger, 3D) och **Z under musen** i 3D-vyn. Med
  nollpunkten på bordet visas även Z som det blir i G-koden.
- **Z ändras aldrig av sig själv.** Förut trycktes en modell som var högre än materialet ihop i
  höjdled när den lästes in. Nu behålls de riktiga måtten; det som inte ryms i materialet fräses
  inte, och 3D-vyn varnar. Skalad modell varnas i orange med knappen **Gör 1:1**.
- **Planing** (ficka som går ut över materialets kanter) finns som val för fickor.
- **Lägg den här ytan i materialets ovansida (Z 0)**: flyttar modellen i höjdled så att en
  klickad yta blir ovansidan.

Nytt i 1.9 (simuleringen kontrollerar mer, idéer från MitCAD):
- **Jämför med modellen.** När en 3D-modell (STL eller relief från bild) är öppnad färgas
  simuleringen efter hur mycket material som är kvar ovanför modellen: trä = färdigt
  (mindre än 0,1 mm kvar), turkos = lite kvar, lila = 2 mm eller mer, **rosa = fräsen har
  skurit in i modellen**. Under reglaget står hur mycket som är kvar som mest och hur stor
  del av ytan som inte är färdig. Rutan **Jämför med modellen** stänger av färgerna.
  Färgerna visas när uppspelningen står still. Gäller vanlig fräsning ovanifrån (inte Runt om
  eller Tvåsidig).
- **Inskärning i modellen** varnas med bearbetningens namn och hur djupt det gick, och syns
  som rosa prickar.
- **Skaft och spännhylsa.** Simuleringen kontrollerar att skaftet ovanför skärlängden och
  spännhylsan (ER11-mutter, ca 16 mm) ovanför utsticket inte kommer ner i material som finns
  kvar. Det gäller till exempel en 1 mm fräs med 3,175 mm skaft i ett djupt spår, eller ett
  för kort utstick i en djup 3D-modell. Krockarna syns som orange prickar och varningen säger
  vad som tog i och hur mycket. Ange skärlängd och utstick för fräsen i verktygsbiblioteket så
  blir kontrollen rätt.
- **Rättat: T/M6 skickades till GRBL.** Med verktygsbyte "En fil med T/M6" och **Skicka**
  direkt från POcam fick varje fil ändå raden `T1 M6`, som GRBL svarar error:20 på. Nu blir det
  en fil per fräs utan M6 när POcam skickar själv (filen du sparar för UGS, bCNC eller gSender
  har kvar T/M6).
- **Låtsas-CNC:n är mer lik GRBL:** rader längre än 79 tecken ger error:11 och bågar delas
  upp som med $12 = 0,002 mm.
- **Testerna kör G-koden genom låtsas-CNC:n** som en sändare, rad för rad: 2D (borrning,
  adaptiv ficka, profil med flikar, V-carve, fasning), 3D grov och fin, kretskort, tvåsidig,
  Runt om och båda sätten att byta verktyg. Ingen fil får ge error eller ALARM, och det
  maskinen fräser jämförs med simuleringen ruta för ruta.

Nytt i 1.8.2 (höjdkarta: Z nollställs inte fel av misstag):
- Med höjdkarta kan Z bara nollställas på kartans första punkt. Det gäller både knappen
  **Z = 0** och **Mät Z med touch plate** i Skicka-fönstret. Står fräsen någon annanstans
  erbjuder programmet att åka dit först. Förut gick det att nolla Z vid X0 Y0 efter
  mätningen, och då försköts hela kartan med ytans höjdskillnad mellan punkterna.
- Kontrollerat: kompensationen (bilinjär mellan punkterna, långa linjer delas upp, Z läggs
  till åt rätt håll) och isoleringens avstånd till kopparen (spårets halva bredd på valt
  djup, utanför kopparkanten) räknas rätt. Ett test fräser ett buktigt kort i en
  låtsasmaskin och mäter djupet under ytan.

**Blir ledarna för smala?** Banan läggs så att spårets kant precis tangerar kopparen, med
spårets bredd räknad från fräsens spets och vinkel i verktygsbiblioteket. Går fräsen djupare
än inställt (skev skiva utan höjdkarta) eller är spetsen bredare än det som står i
biblioteket, blir spåret bredare och äter av ledarna. Billiga "0,1 mm"-fräsar är ofta
0,15-0,2 mm i spetsen, och spetsen slits. Mät ett frässpår med lupp eller skjutmått och
ställ in spetsens bredd i verktygsbiblioteket så att "Spårets bredd" i kretskortsguiden
stämmer med det du mätte.

Nytt i 1.8.1 (kretskort: isoleringen går inte djupare än inställt):
- **Höjdkarta + fräsbyte gav för djupa spår.** Höjdkartan räknar alla höjder från sin
  första mätpunkt. Efter ett fräsbyte (t.ex. planfräs för Rensa koppar och sedan V-fräs för
  isoleringen) mättes Z om med touch plate på bytesplatsen eller där fräsen råkade stå. Låg
  ytan lägre där än vid kartans första punkt blev hela isoleringen så mycket djupare. I ett
  test med en skiva som buktar 0,15 mm blev 0,06 mm hela 0,095 mm. Nu åker fräsbytet
  ("Verktygsbyte: en fil med paus") till höjdkartans nollpunkt innan Z mäts, och knappen
  **Mät Z med touch plate** i Skicka-fönstret erbjuder att åka dit först när en höjdkarta
  används.
- **Z mäts i två steg:** snabbt ner tills kontakt, 1 mm upp, sedan långsamt (15 mm/min).
  GRBL bromsar in efter kontakten och nollställer där maskinen stannade, vilket gjorde Z0
  0,01-0,02 mm för lågt. Gäller touch plate, fräsbyte och höjdkartan.
- **Kretskortsguiden minns förra gångens val** (djup, fräsar, varv, sidsteg, rensa koppar,
  tjocklek). Förut började djupet alltid på 0,1 mm.
- Tipset vid djupet förklarar hur djupt man ska gå: lite mer än kopparen, t.ex. 0,06-0,08 mm
  för 35 µm koppar och 0,1 mm för 70 µm. Med V-fräs blir spåret också bredare ju djupare.

**Fräser kortet ändå för djupt?** Kontrollera i den här ordningen:
1. Djupet i kretskortsguiden (eller i bearbetningen Isolering). Det är djupet under ytan där
   Z = 0, inte koppartjockleken. 0,1 mm är standard.
2. Touch plattans tjocklek (Skicka-fönstret och Maskin-inställningarna): mät den med
   skjutmått. Står det 15 mm men plattan är 14,9 mm blir allt 0,1 mm för djupt.
3. Ligger skivan plant? Dubbelhäftande tejp och en skev offerskiva ger lätt 0,1-0,2 mm.
   Mät en höjdkarta med **Sond** innan isoleringen och nollställ inte Z efter det, utom vid
   höjdkartans nollpunkt.
4. Z-axelns steg per mm (GRBL `$102`). Kör 10 mm upp och mät med skjutmått.

Nytt i 1.8 (tvåsidig fräsning i 3D, snabbare simulering):
- **Tvåsidig fräsning visas i 3D från båda sidor.** Simuleringen fräser sida 1 (med
  styrhålen), vänder materialet runt den vändaxel du valt och fräser sida 2. Det som tas
  bort på den ena sidan syns från den andra. Dra med vänster musknapp för att vrida
  kameran och titta underifrån. **Vänd materialet** (bredvid hastigheten): på = materialet
  vänds mellan sidorna, av = det ligger still och fräsen kommer underifrån på sida 2.
- **Längd, bredd och tjocklek** på materialet anges direkt under **Tvåsidig**, och knappen
  **Anpassa materialet efter ritningen** gör det så stort som delen + plats för styrhålen
  (hålets avstånd + halva diametern + 3 mm) på de två kanter där hålen sitter och 5 mm
  på de andra. Allt läggs sedan mitt på materialet. Dialogen varnar om materialet är för
  litet för hålen.
- **Tvåsidig och Runt om går inte att ha på samtidigt.** Slår du på det ena stängs det
  andra av (dialogen säger till). Knapparna i verktygsfältet visas intryckta när läget är
  påslaget.
- **Bara ett språk kan vara markerat.** Förr kunde både Svenska och English vara ibockade
  om man bytte språk och sedan tillbaka. Samma sak för temat.
- **Simuleringen runt om (4 sidor) är mycket snabbare.** Ytan räknas nu bara om där
  fräsen faktiskt har tagit bort material, och ljuset (normalerna) räknas med numpy i
  stället för en långsam loop. Uppspelningen går från några få bilder per sekund till
  full fart, och det gäller även den nya tvåsidiga simuleringen.

Nytt i 1.7 (simulering runt om i 3D):
- **Simuleringen visar hela stången i 3D** när Runt om är påslaget. Alla vyer simuleras i
  ordning: vy 1 fräses, stången vrids ett kvarts varv (mot dig, som när du vrider den för
  hand), vy 2 fräses och så vidare. Det som fräses i en vy syns från alla håll, så du kan
  vrida kameran (vänster musknapp) och titta på delen runt om, även underifrån.
- **Vrid stången** (bredvid hastigheten): på = stången vrids mellan vyerna och fräsen
  kommer alltid uppifrån. Av = stången ligger still som i vy 1 och fräsen kommer från den
  sida som fräses.
- Raden under bilden visar vilken vy som fräses (t.ex. *Vy 2 av 4*). Dra i reglaget för att
  spola, ⏭ visar den färdiga delen.
- Snabbförflyttningar genom material räknas nu mot det som verkligen finns kvar, även
  material från de andra vyerna.

Nytt i 1.6.1 (Runt om med rektangulär stång):
- **Stången behöver inte vara fyrkantig.** Under **Runt om** anger du längd (X), bredd (Y)
  och höjd (Z) var för sig. I vy 2 och 4 ligger stången på kanten, så bredd och höjd
  byter plats. Förut blev vy 2 och 4 fel (modellen stack ut ur stången i simuleringen)
  om Y och Z inte var lika.
- **Anpassa stången efter modellen**: en knapp i Runt om som sätter stångens mått till
  modellen + 2 mm i tvärsnitt och + 20 mm i längd.
- Varningarna visar nu modellens och stångens mått i Y × Z, och längden i X.

Nytt i 1.6 (flytta enskilda objekt, rita enkla figurer):
- **Flytta en text eller figur för sig**: markera den och dra den med musen, eller tryck
  **Flytta** (M) och använd piltangenterna (Skift = 10 mm, Ctrl = 0,1 mm). Är något från
  filen eller 3D-modellen markerat (eller inget alls) flyttas allt, som förut.
- **En ny text läggs inte ovanpå** det som redan finns, utan ovanför. Materialet görs
  större om den inte får plats.
- **Rita**: knapparna **Linje**, **Rektangel** och **Cirkel** i raden ovanför ritningen.
  Dra med musen (rektangel från hörn till hörn, cirkel från mitten och ut). Måtten visas
  medan du drar, och allt hamnar på 0,1 mm. Esc avslutar. Den nya figuren blir markerad,
  så att du kan välja + Profil, Ficka, Borra (cirkel) eller gravera (profil på linjen).
- **Exakta mått**: dubbelklicka på en figur för att skriva in läge, storlek, hörnradie
  och vinkel.
- **Ta bort**: markera en text eller figur och tryck Delete. Bearbetningarna behåller
  sina övriga former.

Nytt i 1.5.2 (rullning):
- **Guiden** rullar när en sida inte får plats (liten skärm, stor text eller engelska), i
  stället för att texten klipps av.
- **Alla dialoger** (text, 3D-modell, bild, kretskort, tvåsidig, runt om, sond,
  verktygsbibliotek, nollpunkt …) rullar när innehållet inte får plats. OK/Avbryt ligger
  kvar längst ner. Dialogen öppnas så stor som innehållet, men aldrig större än skärmen.
- **Vänsterpanelen** rullar även i sidled: listrutor krymper inte under 150 px, så att
  texten syns. Håll musen över en listruta för att se hela texten.

Nytt i 1.5.1 (hållflikar):
- **Flikarna försvann** när två markerade former hade samma kant, t.ex. *STL kontur* och
  *STL plan yta* på en skylt. Båda ringarna fräses, och flikarnas lägen räknades från
  var fräsen började, så den andra ringen skar bort den förstas flikar. Nu fräses samma
  kurva bara en gång, och flikarna placeras från en fast punkt på kurvan.
- **Dra flikarna**: välj en profil med hållflikar och tryck Generera. Flikarna syns som
  orange rutor på banan i ritningen. Dra en ruta dit du vill ha fliken, så räknas banan om.
  Ändrar du antalet flikar fördelas de jämnt igen. Flyttar eller vrider du ritningen följer
  flikarna med.

Nytt i 1.5 (3D-finish mellan bokstäver, mörkt tema):
- **Linjer + höjdkurvor** fräser nu hela golvet mellan och runt upphöjda bokstäver. Förr
  slutade linjerna nästan 1 mm från varje vägg när fräsen var en V-fräs (marginalen räknades
  på hela diametern, 6 mm), och höjdkurvorna går bara på de branta väggarna. Remsan däremellan
  blev ofräst, så väggarna såg sågtandade ut. Nu går linjerna ända fram till väggens fot och
  höjdkurvorna överlappar dem med 1,5 sidsteg. Testskylten "WROOM" med V-fräs 60°: inget kvar
  över 0,15 mm (förr 5 % av ytan, upp till 1 mm), och ingen inskärning i modellen. Kulfräs blir
  också lite bättre. Bild: `bilder/3d-finish-bokstaver-fore-efter.png`.
- **Varning för ränder med V-fräs**: är sidsteget bredare än spetsen (t.ex. 5 % av 6 mm =
  0,3 mm med en 0,2 mm spets) blir det ränder på plana ytor. Varningen säger hur djupa de
  blir och vilket sidsteg som ger en slät yta (för V-fräs 60° 0,2 mm: högst 3 % eller 0,21 mm).
- Varningen "x % av modellens yta når inte" säger för V-fräsar att väggarna blir sneda
  (fräsens vinkel), eftersom en V-fräs inte kan göra lodräta väggar.
- **Mörkt tema** som standard: mörkgrå paneler, blå accent, skarpare hörn och ljusa linjer
  på mörk botten i ritningen, i stil med moderna CAD-program. Det ljusa temat finns kvar
  under **Inställningar > Tema** (gäller från nästa start, som språket).

Nytt i 1.4 (sidsteg i procent eller mm):
- **Sidsteg** kan anges i **%** av fräsens diameter eller i **mm**. Välj enhet i rutan
  bredvid talet. Byter du enhet räknas talet om, så att det faktiska sidsteget blir
  detsamma. Bredvid visas samma sidsteg i den andra enheten (t.ex. "= 1.27 mm").
- Tidigare var sidsteget ett heltal i procent, minst 5 % och i steg om 5 %. Det fanns
  ingen bra anledning till det. Nu går det från 0,5 % (med decimaler) eller 0,005 mm, så
  ett fint sidsteg på t.ex. 0,1 mm med kulfräs för 3D-finfräsning går att ställa in.
- Valt mm gäller oavsett fräs: byter du verktyg stannar sidsteget i mm. Valet sparas i
  projektet och, i verktygsbiblioteket, för varje fräs.
- Blir sidsteget större än fräsens diameter blir siffran bredvid orange (det blir kvar
  ränder mellan varven).
- Procenten räknas på skärdiametern (V-fräs i 2D: spetsen), vid isolering på spårets
  bredd. Sidsteget syns under **Visa avancerade inställningar**.

Nytt i 1.3 (flytta objektet på materialet):
- Knappen **Flytta** (eller M) i raden uppe till vänster i ritningen: dra allt på
  materialet med musen, eller flytta med piltangenterna (1 mm, Skift = 10 mm,
  Ctrl = 0,1 mm). Ritning, texter och 3D-modell flyttas tillsammans, i steg om 0,1 mm.
  Tryck Flytta eller M igen för att sluta flytta.
- **Centrera** lägger allt mitt på materialet. Båda finns också under menyn Visa.
- Statusraden visar var allt hamnade, och varnar om något ligger utanför materialet.
  Tryck Generera efteråt.

Nytt i 1.2 (slimmare vänsterpanel):
- **Storlek** direkt under materialvalet i vänsterpanelen: bredd × längd × tjocklek i mm.
  Gäller bara det här jobbet och sparas i projektet, materialbiblioteket ändras inte.
- Vänsterpanelens delar (Maskin och material, Lägg till – 2D/3D, Bearbetningar,
  Inställningar) **fälls ihop och ut** med ett klick på rubriken. Programmet kommer ihåg
  vilka som är ihopfällda. 3D-delen är ihopfälld från början.
- **Renare och slimmare stil:** smalare listrutor och sifferfält med rundade hörn och
  diskreta pilar, mindre knappar för bearbetningarna och tätare listor.

Nytt i 1.1.2 (menyrad, och verktygsfältet får plats):
- **Menyrad** överst: Arkiv, Redigera, Visa, Projekt, Bearbetning, Maskin, Inställningar
  och Hjälp. Allt som finns i verktygsfältet och vänsterpanelen finns där också, plus
  *Spara som …*, *Avsluta* och språkvalet (Inställningar > Språk / Language).
- Ikonerna i verktygsfältet är lite mindre, och fältet anpassar sig till fönstrets bredd:
  i ett smalt fönster blir knapparna tätare, och i ett ännu smalare visas bara ikonerna
  (namnet syns när du håller musen över). Alla knappar syns alltid.
- Språket kan också bytas under **Hjälp** (knappen *Byt språk*).

Nytt i 1.1.1 (kraschlogg):
- Allt som går fel skrivs till **loggfilen** `.cnccam/logs/pocam.log` i din hemkatalog
  (Windows: `C:\Users\<namn>\.cnccam\logs`). Det gäller fel i beräkningen, simuleringen,
  sändningen till maskinen och i fönstren, och även hårda krascher (då skrivs var
  programmet var i alla trådar). Loggen visar också vad du gjorde precis innan
  (öppnade fil, Generera, Skicka, Starta …).
- Ett fel visas i en ruta med var loggen ligger och knappen **Öppna loggmappen**.
  Kraschade programmet helt syns det nästa gång du startar. Hjälp har också knappen.
- **Windows:** Start-menyn har *POcam felsökning (visar fel)*, och mappen har
  `felsok_windows.bat`. Den startar POcam med ett fönster som visar alla meddelanden
  och stängs inte förrän du trycker en tangent. Fel vid start (t.ex. något som saknas)
  visas nu i en ruta i stället för att ingenting händer.
- 3D-vyerna delar nu OpenGL-kontext, vilket undviker en vanlig orsak till sporadiska
  krascher i grafikdrivrutiner på Windows.

Nytt i 1.1 (maskin och material i vänsterpanelen, engelska):
- Överst i vänsterpanelen visas vald **CNC-fräs** och **Material** i varsin rullgardinslista.
  Byt där direkt. Byter du material frågar programmet om matning och skärdjup ska räknas om.
- I verktygsfältet är **Material** och **CNC-fräs** nu två knappar med egna ikoner:
  Material öppnar material, storlek och nollpunkt, CNC-fräs öppnar maskininställningarna.
  **Zooma** (visa allt) har flyttat till raden uppe till vänster i ritningen, bredvid Vrid.
- **Språk:** knappen med jordgloben uppe till höger väljer **Svenska** eller **English**.
  Valet sparas i inställningarna och gäller från nästa start. Kommentarerna i G-koden
  är fortfarande på svenska.

Nytt i 0.22 (material- och maskinbibliotek):
- Under **Material** finns knappen **Bibliotek …** bredvid både Material och Maskin. Där
  kan du lägga till nya (**Ny**), kopiera ett befintligt (**Klona**), ändra och ta bort.
- Material: namn, beskrivning, spånbelastning, skärdjup per varv (% av fräsens diameter),
  högsta matning, matning nedåt och färg i simuleringen. Matning och skärdjup för alla
  verktyg räknas ut från värdena.
- Maskiner: namn, arbetsområde, spindelns maxvarv, GRBL $30, maxfart och acceleration
  ($110–$122), hur mycket starkare än en vanlig 3018 den är, säker höjd och glapp.
- **Spara som ny …** sparar inställningarna i Material-fönstret som en egen maskin.
- De inbyggda materialen och maskinerna kan ändras men inte tas bort, och **Återställ**
  ger tillbaka programmets värden. Egna sparas i `~/.cnccam/materials.json` och
  `~/.cnccam/machines.json`, precis som verktygsbiblioteket.

Nytt i 1.0 (POcam):
- Programmet heter nu **POcam** och har en egen logga (fönster, Start-meny, skrivbord).
- **Riktig installation** för Windows och Linux, utan adminrättigheter, med genvägar,
  uppdatering (kör installationen igen) och avinstallation. Inställningar och bibliotek
  behålls vid uppdatering.
- **Sätt X och Y:** när nollpunkten är ett hörn visar fönstret att du bara behöver nudda
  **en X-kant och en Y-kant**, och vilka (de gröna knapparna med ★).
- Sista genomgång: alla 148 tester går igenom, en onödig beräkning i fickfräsningen är
  borttagen, och startskripten installerar om delar bara när requirements.txt ändrats.

Rättat i 0.21.3:
- Former från en 3D-modell (eller en bild som blivit relief) som man öppnat tidigare låg
  kvar i ritningen när man valde en ny fil i guiden. De syntes som extra konturer, fick
  egna bearbetningar och **vreds inte med** när man vred resten. Nu försvinner de när
  modellen inte längre är öppen.
- När en öppen 3D-modell vrids behåller bearbetningarna sina former (modellens former
  räknas om och kunde tidigare byta plats med varandra).

Rättat i 0.21.2:
- Efter **Vrid** (eller när ritningen flyttats eller bytts) visas inte längre de gamla
  verktygsbanorna kvar i den gamla vinkeln. De ligger på fel ställe, så de döljs tills du
  trycker Generera.
- Har du bara ändrat inställningar (t.ex. djup) ritas den gamla banan svagt grå tills du
  genererat om, så att du ser vilka banor som inte är aktuella.

Rättat i 0.21.1:
- **Material och maskin** går att rulla i stället för att raderna trycks ihop på en låg
  skärm. Maskininställningarna ligger i två kolumner, och knapparna Centrera ritningen och
  Materialet efter ritningen syns tydligt (även när de är avstängda för att ingen ritning
  är öppen).
- **Simuleringen** såg ut att fräsa bort allt material under uppspelningen och "blinkade"
  sedan till rätt resultat. Det var den glesare bilden som visas medan den spelar, som
  visade det djupaste värdet i varje ruta. Tunna spår (som isolering på kretskort) fick
  då hela ytan att se bortfräst ut. Nu visas medelvärdet, så bilden stämmer hela tiden.

Nytt i 0.21 (vrida i ritningsfönstret):
- Uppe till vänster i ritningsfönstret finns **Vrid**: 90° åt vänster, 90° åt höger och
  **Vinkel …** för valfri vinkel. Kortkommandon: **R** vrider 90° medurs, **Shift+R** moturs.
- Allt som ligger på materialet vrids tillsammans: ritningen (DXF, SVG, Gerber),
  vektoriserade bilder, texter och 3D-modellen (även reliefer och litofaner från bilder).
- Hamnar något utanför materialet flyttas allt in igen, och materialet görs större om
  det inte får plats.
- Vridningen sparas i projektet. Bearbetningarna behåller sina former, så tryck bara
  Generera efteråt.

Nytt i 0.20 (rensa koppar):
- Ny bearbetning **Rensa koppar**: en planfräs (helst 0,8–1 mm) fräser bort all koppar som
  inte hör till ledarna och pads, ända ut över kortets kant. Bara ledarna blir kvar, så
  kortet blir lätt att löda utan kortslutningar.
- Fräsens kant håller ett avstånd till kopparen ("Lämna material"). Där tar isoleringen
  över som finskär runt ledarna, och de två överlappar så att ingen koppar blir kvar
  emellan. Rensningen görs före isoleringen, på kopparens djup (0,1 mm) i ett enda varv.
- Välj **Rensa bort all oanvänd koppar** i kretskortsguiden, eller lägg till rutan
  **Rensa koppar** under Lägg till – 2D.
- Fler isoleringsvarv ger bredare isolering. Sidsteget räknas på spårets bredd (V-fräsen
  är bara ca 0,15 mm bred på 0,1 mm djup), så 10 varv blir knappt 1 mm. Tryck Generera
  efter att du ändrat antalet varv.

Nytt i 0.19 (kretskort från Gerber):
- **Öppna en Gerber-fil** (t.ex. `kort-F_Cu.gtl` från KiCad) med Öppna, eller välj
  **Ett kretskort** i guiden. Programmet letar upp de andra lagren i samma mapp:
  koppar ovansida, koppar undersida, kontur (Edge.Cuts) och borrfiler (Excellon).
- Kopparen läses som ytor: pads (runda, fyrkantiga, ovala, rundade rektanglar och
  KiCads makron), ledare med sin riktiga bredd, bågar och fyllda ytor (ground plane),
  även urtag (LPC). Allt slås ihop till sammanhängande kopparytor. Det var därför
  SVG-exporten bara gav ytterkonturen: där är ledarna bara öppna linjer.
- **Kretskortsguiden** visar en förhandsbild och vilka filer som hittades, och frågar
  efter sida (ovansida, undersida eller båda), isoleringsfräs, djup (0,1 mm), antal varv,
  sidsteg, tjocklek och hållflikar. Den visar hur brett spåret blir.
- Den skapar bearbetningarna: **Isolering** (ny bearbetning: fräsen går runt varje
  kopparyta, ett eller flera varv), **borrning med en bearbetning per hålstorlek**,
  avlånga hål, isolering av undersidan och **utskärning längs konturen med flikar**.
- Borrar som saknas läggs till i verktygsbiblioteket ("Borr 0,8 mm (kretskort)").
  Hål större än 1,6 mm fräses med spiral med en fräs som får plats.
- **Undersidan speglas.** Bara undersidan: allt speglas och kortet läggs med kopparen
  uppåt. Båda sidor: ovansidan och hålen fräses först, sedan vänds kortet över två
  styrstift (Tvåsidig) och undersidan och utskärningen fräses som sida 2.
- Isoleringen varnar när två kopparytor ligger så nära att fräsen inte kommer emellan.
- Mät kortets yta med **Sond** (höjdkarta) innan isoleringen, så följer fräsen ytan.
  Kopparen är bara 0,035 mm tjock.
- Projektet sparar vilka Gerber-filer det kom ifrån och läser in dem igen när det öppnas.
- Isolering finns också som ruta under "Lägg till – 2D" för egna ritningar.

Nytt i 0.18 (Generera, som i en slicer):
- **Banorna räknas när du trycker Generera** (verktygsfältet eller Ctrl+R), inte varje gång
  du ändrar något. Programmet hänger sig därför inte medan du ställer in djup, verktyg och
  flikar, inte ens med stora 3D-modeller.
- Beräkningen går i bakgrunden. En förloppsindikator nere till höger visar vilken
  bearbetning som räknas och hur långt den kommit, och **Avbryt** stoppar den (banorna från
  förra gången ligger då kvar). Du kan fortsätta ändra medan den räknar.
- Ändrade bearbetningar får **⟳** framför sig i listan och knappen Generera blir orange.
  Statusraden visar "Ändrat: tryck Generera" och tiden från förra beräkningen. Med matning
  efter ingrepp blir också bearbetningarna efter en ändrad bearbetning markerade, eftersom
  deras matning beror på vad som redan är bortfräst.
- **Spara G-kod**, **Skicka**, **Sond** och fliken **Simulering** genererar själva först om
  banorna inte är aktuella. Guiden genererar när den är klar.
- Bearbetningar som bockats av eller tagits bort visas inte, även innan du genererat om.

Nytt i 0.17 (matning efter ingrepp):
- **Varje bit av banan får egen matning.** Förr gällde en matning för hela bearbetningen.
  Nu mäter programmet hur mycket av fräsens främre halva som har material framför sig,
  längs hela banan och med det som tidigare bearbetningar redan tagit bort. Två regler:
  - **Smal remsa** (adaptiv rensning, trokoider, sista varvet längs väggen, finfräsning
    efter grov): spånan blir tunnare än matning per skär, så fräsen gnider, blir varm,
    bränner trä och smälter plast. Matningen höjs så att spånan blir lika tjock som avsett:
    20 % av diametern ger 1,2×, 10 % ger 1,5× (högsta höjningen, kan ändras).
  - **Fullt spår mitt i en lättare bana** (första varvet i en ficka, inre hörn): båda
    sidor av fräsen skär, kraften blir ungefär dubbelt så stor och ramen böjer sig. Där
    sänks matningen till 80 %. En profil som hela vägen går i fullt spår behåller sin
    matning, eftersom den redan är vald för det.
- Gäller planfräsar i ficka, profil och 3D grov. Kulfräsar och V-fräsar (3D fin, V-carve,
  fasning), nedmatning och ramper ändras inte. Banan är exakt densamma; bara F-värdena ändras.
  Korta höjningar (under 3 mm) görs inte, och matningen ändras i steg om 10 %, så att GRBL
  går jämnt och bågarna (G2/G3) hålls ihop.
- Den fasta höjningen på 1,25× för adaptiv rensning är borta när funktionen är på. Mätningen
  visade att adaptiv rensning i praktiken ofta tar ca 30 % av diametern och inte de 20 %
  den är inställd på, så den fasta höjningen var för hög på sina ställen.
- **Inställningar:** *Material och maskin > Matning efter ingrepp* (på/av, högsta höjning,
  matning i fullt spår). Per bearbetning (avancerat läge): *Matning efter ingrepp*.
  G-koden får en kommentar med hur mycket matningen varierar, t.ex. `80-150 %`.
- Mätt med exemplen (LUNYEE-profilen, 3,175 mm planfräs, beräknad tid jämfört med 0.16.3):
  hjärta, adaptiv ficka 3 mm 11,2 → 9,6 min; skylt med ficka och utskärning 11,9 → 12,1 min
  (offset) och 10,8 → 11,3 min (adaptiv); 3D grov kupol 42,4 → 43,8 min, trappa 28,6 → 29,0
  min. Tiden blir alltså ungefär densamma; vinsten är jämnare belastning: sänkt i kraftspikarna
  och höjd där fräsen annars gnider.
- Beräkningen tar 0,2–0,6 s för en 2D-bearbetning och några sekunder för stora 3D-grovbanor
  (kupolen ca 5 s). Resultatet sparas, så när du ändrar en bearbetning räknas bara den och de
  efter den om.

Nytt i 0.16.3 (runda hål såg kantiga ut i simuleringen):
- Simuleringen räknar materialet i ett rutnät (0,05–0,2 mm per ruta), så en rund vägg blir en
  trappa av små raka bitar. Ljuset räknades direkt på trappan: väggarna blev randiga, och där
  trappan har långa raka steg (överst, nederst och på sidorna av ett hål) såg hålet platt ut,
  fast banan och G-koden är runda. Nu räknas ljuset på en lätt utjämnad yta och efter vilket
  håll väggen vetter åt, som på en riktig yta. Väggarna blir släta och hålen runda (ojämnheten
  längs en vägg 0,08 → 0,007). Genomskurna hål smetar inte längre upp mörk färg längs väggen.
  Simuleringen räknar fortfarande lika noga; bara bilden har ändrats.

Nytt i 0.16.2 (runda hål med raka sidor):
- **Glappkompensation** (Material > Maskin: *Glapp X* och *Glapp Y*). Programmet skriver redan
  cirklar som G2/G3 och avviker högst 0,01 mm från cirkeln, men på en 3018 finns glapp i
  skruvarna. Där X eller Y byter riktning (hålets fyra sidor) står fräsen still tills glappet är
  upptaget, och det blir ett plant parti. Med ett värde här lägger G-koden in en kort extra
  rörelse i vändpunkten. I testet (0,15 mm glapp) avvek hålet upp till 0,075 mm på 70 % av varvet;
  med kompensation blev det runt inom 0,01 mm. Värdet sparas för maskinen och gäller alla projekt.
  **Mät glappet:** jogga mot en fast kant med ett papper emellan i 0,01 mm-steg tills pappret
  kläms. Jogga sedan tillbaka 0,01 mm i taget och räkna stegen tills pappret släpper. Det är
  glappet. Gör det för X och för Y. Kontrollera också att skruvarna i axelkopplingarna sitter
  fast: en lös koppling ger samma fel, fast värre.
- Bågar från SVG och DXF delas finare (högst ca 0,01 mm fel i stället för 0,02–0,03 mm).

Nytt i 0.16.1 (nollning och hemkörning, efter en krasch in i gränsbrytaren):
- **Sätt X och Y, kantknapparna:** trycker man på flera knappar utan att jogga emellan flyttades
  nollpunkten varje gång (X = 0, sedan −1,1, sedan 61,1 …), och *Åk till X0 Y0* körde sedan
  61 mm åt vänster och 31 mm framåt, rakt in i gränsbrytaren. Nu vägrar programmet sätta en axel
  på ett annat sätt om fräsen inte flyttats sedan förra gången, och säger varför. Samma knapp
  igen (t.ex. ändrat papper) går bra. *Vänster/Höger kant här* kräver också att fräsen flyttats.
  Knapparna fungerar bara när maskinen står still (inte under joggning).
- **Åk till X0 Y0** frågar först och säger hur långt och åt vilket håll fräsen åker, och varnar
  om det är längre än materialet.
- **Hemkör:** programmet läser maskinens inställningar när den ansluts. Är hemkörning avstängd
  ($22=0, som på LUNYEE 3018 från fabrik) skickas inget $H, i stället förklaras att man nollar
  mot materialet som vanligt. Är den påslagen visas åt vilket håll varje axel kör ($23) innan.
- **Larm från gränsbrytare:** efter larm 1 (och 2) tar GRBL inte emot något förrän den
  återställts. *Lås upp* återställer nu först och skickar sedan $X. Joggknapparna är avstängda
  under larm (förr gav de error:8), och meddelandet säger att X, Y och Z ska sättas igen.

Nytt i 0.16 (optimering: kortare tid, färre lyft, mindre luftskär). Mätt i testfallen med maskinens
egna värden ($110–112, $120–122). Inga krockar, alla fyra kanter fräses, finytan lika bra som förr:
- **3D grov går nu i ringar runt modellen** på varje nivå (förr rader längs X med lyft vid varje
  rad). Z-axeln är långsam på 3018 (300 mm/min), så lyften stod för nästan halva tiden.
  Kupol 16,6 → 9,2 min (lyft 219 → 12), trappa 7,1 → 5,8 min (63 → 17), platta 7,9 → 6,9 min
  (37 → 9), relief 24,8 → 20,7 min (233 → 111). Varvet längs nederkanten från 0.14.1 behövs inte
  längre: ringarna tar kanterna av sig själva. Lite mer material kan stå kvar till finfräsningen
  (kupol i snitt 0,72 → 0,79 mm), vilket finfräsen tar.
- **3D fin, rader:** raderna klättrar inte längre upp i den påhittade kanten runt zonen och
  fräsen går ner direkt till nästa rad i stället för att lyfta. Kupol X 19,0 → 12,9 min (luftskär
  959 → 5 mm), med skärdjup per varv 50,5 → 34,6 min, trappa 11,4 → 9,3 min. X+waterline 28,3 →
  22,0 min, och raderna hoppar över de branta partier som waterline ändå tar.
- **Säkrare 3D:** några snabbförflyttningar kunde gå genom kvarstående trappsteg efter grov
  (kupol waterline efter grov: 1 krock → 0). De går nu med matning eller lyfter först.
- **Profil med ramp:** rampen tar bara början av varje varv och resten går plant, och på botten
  körs bara rampens bit igen (förr ett helt extra varv). Skylt 4,7 → 4,4 min, hjärta 1,6 → 1,4
  min, fas 1,5 → 1,2 min. Flikarna står kvar.

Nytt i 0.15: **Runt om** (3+1, verktygsfältet). Fräs en STL från alla fyra sidor av en
fyrkantig stång som du vrider för hand ett kvarts varv mellan sidorna (eller 2 sidor: ovan och
under). Modellen läggs på stångens mittlinje och varje vy fräser 3D grov + 3D fin ner till
strax under mitten (överlapp 0,5 mm). En hållpinne längs mittlinjen (4 mm) håller delen kvar i
stångens ändar tills sista vyn är klar; såga loss och putsa. G-koden blir ett jobb per vy och
fräs (`del_vy1_…`, `del_vy2_…`). Skicka pausar mellan vyerna och säger hur du vrider (mot dig)
och nollar om: X mot stångens vänstra ände och Y mot framkanten med *Hjälp att sätta X/Y*, Z med
plattan. Välj vilken vy som visas i 2D, 3D och Simulera i samma fönster.

Nytt i 0.14.1:
- **3D grov "Bara runt modellen" missade kanter:** raderna går längs X, och den smala remsan längs nederkanten (och ibland överkanten) hamnade mellan två rader och fräsdes aldrig. Nu går fräsen ett varv längs kanten på varje nivå där raderna inte nådde. Alla fyra kanterna fräses (test med en platta: under/över 0 % → 100 %). Grovfräsningen tar därför längre tid, eftersom den nu gör det som saknades.
- **Programmet hängde efter relief från bild:** modellens kontur räknades genom att slå ihop alla trianglar (över 300 000 för en relief), 12–13 s varje gång något ändrades, för både grov och fin. Nu räknas konturen från en höjdkarta och sparas: 13 s → 1 s.

Nytt i 0.14 (granskning, säkerhetsrättelser):
- **Verktygsbyte med touch plate (en fil):** efter mätningen körde fräsen med G0 ner till säker höjd (5 mm), som ligger *under* plattans ovansida (15 mm), alltså rakt ner i plattan. Nu lyfter den uppåt, bytet görs 10 mm över plattan och sökningen är relativ (som Nollställ Z).
- **Adaptiv ficka:** förflyttning strax över förra nivån kunde gå tvärs över en ö eller ett inre hörn (G0 genom 1–2 mm material i en U-formad ficka). Nu lyfts fräsen när vägen inte ligger i det urfrästa området. Krockar i testfallen: 11 → 0.
- **3D fin med skärdjup per varv:** snabbt ner gick till radens lägsta punkt i stället för höjden där fräsen står (G0 ner i material). Rättat, krockar 2 → 0.
- **3D fin, flacka ytor:** förenklingen av raderna kunde låta felet växa och fräsen skar upp till 0,19 mm in i modellen (kupolen). Nu Douglas-Peucker: högst 0,005 mm.
- **G-kod, raka linjer:** sammanslagningen kunde göra svagt böjda banor raka (upp till 0,16 mm fel). Nu kontrolleras alla borttagna punkter: högst 0,002 mm.
- **V-carve, platt botten:** åsarna mellan varven blev 70–100 % av djupet. Nu högst ca 10 % (medeldjup 0,71 → 0,97 mm av 1 mm). Tar längre tid på stora plana ytor: fräs dem hellre som Ficka med planfräs.
- **Stoppa (Skicka):** väntar nu tills maskinen stannat (Hold:0) innan återställning, så att positionen inte tappas (förr fast 0,3 s, inbromsningen tar ca 0,4 s). Nödstopp och Stoppa kan inte längre släppa igenom en rad efter återställningen.

Nytt i 0.13: **Hjälp att sätta X/Y** under Skicka → Nollpunkt. Tre sätt: fräsens mitt över
nollpunkten (ögonmått), fräsen nuddar en kant med pappersmetoden (fräsens radie och pappret
räknas in, oavsett vilket hörn eller mitten som är projektets nollpunkt), eller mitt emellan två
kanter (noggrannast; visar också materialets uppmätta mått). Fönstret kan vara öppet medan du joggar.

Nytt i 0.12:
- **Bildimport**: relief och litofan av foton, och konturer av loggor (se *Bilder* ovan).
- **3D fin med höjdkurvor** (waterline): riktningen *Linjer + höjdkurvor på branta väggar* går
  runt de branta partierna i stället för upp och ner. Kvarlämnat material på branta väggar
  sjönk från 0,45 till 0,14 mm i testmodellen. Guidens *Fin* använder den.
- **Färre lyft**: 3D grov går i en sammanhängande slinga och stannar nere mellan raderna där
  det är säkert (67 → 37 min i testmodellen, utan kollisioner). 3D fin och V-carve stannar
  nere när det är billigare än att lyfta (Z är långsam på 3018). Skylten: 26 → 20 min.
- **Trokoidala spår** i adaptiv ficka: smala spår fräses med små cirklar som flyttar sig
  framåt, i stället för att fräsen går med hela bredden. Bara en nedgång per spår.
- **Kortare förflyttningar**: hål, konturer, V-carve-bokstäver och fickområden ordnas med
  närmaste granne plus 2-opt (10–18 % kortare vägar mellan formerna).

Nytt i 0.11.2: markeringen i 2D-vyn ritas hela vägen runt (en kant kunde saknas), slutna former stängs alltid, och vyn ritas om helt vid ändringar så att inga rester blir kvar.

Nytt i 0.11.1: alla val i guiden är stora av/på-knappar (✅/⬜) som går att klicka på hela ytan. Kryssrutorna fick på vissa datorer ett för litet klickområde.

Nytt i 0.11:
- **Skicka** (Ctrl+M): skicka G-koden direkt till maskinen via USB, som ett tillval till Spara G-kod. Anslut, jogga, nollställ (Z med touch plate, plattans tjocklek sparas), starta/paus/fortsätt/stoppa och ett stort NÖDSTOPP. Jobben är desamma som filerna vid export; mellan jobben pausar programmet för fräsbyte. M0-pauser visar instruktionen. Fel i G-koden pausar maskinen, larm och tappad USB stoppar sändningen. Maskinens läge visas som en grön prick i Simulera. Höjdkartan mäts och läses in automatiskt.
- **Låtsas-CNC** (`lattas_cnc_windows.bat` / `lattas_cnc_linux.sh`, eller `python -m cnccam.grblsim`): ett litet program som beter sig som GRBL 1.1 med dina inställningar ($$), loggar all G-kod (fönster och `cnc_logg.txt`) och visar position och bana. Anslut till `socket://localhost:23000` under Skicka.

Nytt i 0.10:
- **Adaptiv rensning** (Ficka > Strategi = Adaptiv): fräsen tar högst 20 % av diametern i sidled men dubbelt skärdjup, med spiral ner och fronter som växer utåt. Jämn belastning, inga överbelastade hörn.
- **Tvåsidig fräsning** (knappen Tvåsidig): två styrhål borras genom materialet och ner i offerskivan, bearbetningar på Sida 2 speglas automatiskt, och G-koden delas i filer för sida 1 och sida 2.
- **Höjdkarta med sond** (knappen Sond): mätfil som känner på ytan i ett rutnät med G38.2, inläsning av GRBL:s PRB-logg och Z-kompensation i G-koden (bilinjär, långa linjer delas upp). För kretskort och fin gravyr.

Nytt i 0.9.2: LUNYEE-profilen har maskinens egna GRBL-värden (X 5000, Y 2000, Z 300 mm/min, acceleration 200/200/50 mm/s²). Tidsberäkningen räknar fart och acceleration per axel som GRBL, och nedmatningen begränsas till Z-axelns maxfart. Alla sex värden kan ändras under Material > Maskin.

Nytt i 0.9.1: rätt spindelvarv på LUNYEE 3018 Pro Ultra. G-koden skriver nu S = varvtal (S12000 för fullt varv), förut S1000 som bara gav ca 8 % varv om GRBL $30 är 12000. Kolla $30 med $$. Högre matning (trä 3.175 mm: 840 mm/min, nedmatning 340) och snabbare V-fräsning.

Nytt i 0.9: verktygsbyte i en fil (paus + Z-probe med touch plate, eller T/M6 för UGS/bCNC/gSender) eller som förut en fil per verktyg. Hållflikar med sneda sidor och en sammanhängande ramp i profilen (inga hopp upp och ner, ramp skär aldrig i flikarna).

Nytt i 0.8: optimerade banor (en form/bokstav i taget i närmaste ordning, korta lyft på 2 mm inom materialet, ficka klar på alla djup per område, 3D bara runt modellen och ingen fräsning i luften), G-kod med bågar G2/G3 och sammanslagna linjer (kontrollerad mot en GRBL-tolk i testerna), tidsberäkning med acceleration, mjukare simulering och tydligare markering.

Nytt i 0.7: verktygsbiblioteket har mått (skaftdiameter, skärlängd, utstick), material, verktygsnummer och anteckning, med en måttsatt ritning av fräsen. Simuleringen ritar fräsen med skaft och spännhylsa. Varning om man fräser djupare än skärlängden eller utsticket.

Nytt i 0.6.4: V-carve på STL väljer de nedsänkta ytorna (bokstäverna), skarpare simulering och ritningsbild, inga gråa ränder längs sneda väggar i STL-modeller.

Nytt i 0.6.3: fasning/gravering på linjen följer hela slutna former (en rektangel blev en triangel), Fasa väljer 90° V-fräs, simuleringen visar verktygets riktiga form (V-spets, kula).

Nytt i 0.6.2: "Skär loss delen efteråt" i 3D-guiden är nu en stor av/på-knapp.

Nytt i 0.6.1: inga falska prickar/toppar längs kanterna på STL-modeller (fräsen lyfte där), ficka på en plan yta tar alltid med hela ytan så bokstäver och upphöjningar lämnas kvar.

Nytt i 0.6: 2D-bearbetningar på STL-modeller. När en STL laddas tas modellens kontur (en per objekt) och dess plana ytor fram som former. Profil skär ut varje objekt med hållflikar, Ficka fräser de plana ytorna på rätt djup (en ficka per djup). Guiden för 3D kan skära loss delen med flikar. Exempel: examples/trappa.stl.

Nytt i 0.5: modernt utseende med ikoner i verktygsfältet, ikonbrickor för att lägga till bearbetningar (2D och 3D), ikoner i listan och på flikarna.

Nytt i 0.4:
- **V-carve**: gravyr med V-fräs där djupet följer bredden, med skarpa hörn. Snyggast för text och logotyper.
- **Text**: skriv text med datorns typsnitt (+ Text…, eller "Skriv en text" i guiden).
- **Fasning**: snedda av kanter med V-fräs, ange fasens bredd.
- **Spiralborrning**: hål större än fräsen fräses med spiral, riktigt stora hål som ficka.
- **Rampad nedgång**: profil och ficka går snett ner längs banan i stället för rakt ner (på som standard).
- **Restmaterial**: en mindre fräs tar bara hörnen som en större fräs inte kom åt.
- **3D finfräsning** längs X, Y eller korsvis.
- V-fräs 60° och 90° i verktygsbiblioteket.

Inte med (än): adaptiv/trokoidal rensning, gängfräsning (för vek maskin), waterline för 3D och V-carve-inlägg.

Nytt i 0.3.3:
- Skärdjup per varv för 3D finfräsning. Efter en grovfräsning räcker en passage (standard),
  utan grovfräsning fräser den stegvis nedåt. Varning om finfräsningen saknar grovfräsning.

Nytt i 0.3.2:
- Fasta ljusa färger, så att texten syns även när datorn kör mörkt läge

Nytt i 0.3.1:
- Maskinprofil för LUNYEE 3018 Pro Ultra (300 × 180 × 80 mm, 500 W, 12 000 varv) som standard.
  Matning och skärdjup räknas ut för den starkare spindeln. Byt under Material > Maskin.

Nytt i 0.3:
- ★ Guide: steg för steg med stora knappar, från fil till färdig G-kod
- 3D-bearbetning från STL: grovfräsning nivå för nivå och finfräsning längs ytan
- Material med färdiga skärdata för en 3018 (trä, plywood, plast, skum, kretskort, aluminium)
- Enkelt läge som döljer avancerade inställningar
- Instruktion för att köra maskinen när G-koden sparas
- En enda Öppna-knapp för ritningar, 3D-modeller och projekt

Nytt i 0.2:
- Simulering av materialborttagning med uppspelning, spolning och hastighetsval
- Varning när en snabbförflyttning (G0) går genom material
- Markera bara yttre/inre konturer, cirklar, öppna linjer, liknande former eller per lager
- Lägg till eller ta bort enskilda former i en bearbetning (+ och −)
- Profil utan markering väljer bara yttre konturer
- Val av nollpunkt (hörn eller mitten, ovansida eller undersida)

Från 0.1:

- Import av DXF (linjer, polylinjer, bågar, cirklar, splines, ellipser, block) och SVG
- Lösa linjer kopplas ihop automatiskt till slutna former
- Verktygsbibliotek (planfräs, kulfräs, V-fräs) som sparas mellan projekt
- Profil: utsida, insida, på linjen, med- eller motfräsning, hållflikar, lämna material,
  mjuk in- och utkörning (båge), hörnfrigång (dogbone/T-bone)
- Ficka med öar, offset-banor inifrån och ut, hörnfrigång (dogbone/T-bone)
- Spännjärn som hinder: banorna håller avstånd i XY och Z, varning vid krock
- Borrning med stegborrning (GRBL saknar G83, så det skrivs som vanliga rörelser)
- G-kod för GRBL 1.1 med varvtal omräknat till S-värde ($30)
- 2D- och 3D-vy, beräknad körtid, varningar
- Spara och öppna projekt (.cncp)

## LUNYEE 3018 Pro Ultra

Programmet utgår från att GRBL-inställningen `$30` (S-värde vid fullt varv) är 1000, vilket är
standard i GRBL. Kontrollera genom att skriva `$$` i konsolen i Candle och leta upp raden `$30=`.
Står det något annat, ändra "S-värde vid maxvarv" under Material > Maskin till samma tal.

Fräsarna sitter i en ER11-spännhylsa för 1/8" (3,175 mm) skaft, vilket passar fräsarna i
verktygsbiblioteket.

## För utvecklare

```
python -m venv venv
venv/bin/pip install -r requirements.txt     (Windows: venv\Scripts\pip ...)
venv/bin/python -m cnccam examples/skylt.dxf
venv/bin/python -m pytest
```

| Fil | Innehåll |
|---|---|
| `cnccam/geometry.py` | Läser DXF (ezdxf) och SVG (svgelements) |
| `cnccam/tools.py` | Verktygsbiblioteket |
| `cnccam/fileio.py` | Säker skrivning av filer (hela filen eller ingenting) |
| `cnccam/project.py` | Material, maskin, bearbetningar, spara/öppna |
| `cnccam/toolpath.py` | Beräknar banorna (Shapely/GEOS för offset) |
| `cnccam/gcode.py` | Skriver G-kod för GRBL |
| `cnccam/selection.py` | Markering efter typ (yttre/inre konturer, cirklar, lager) |
| `cnccam/simulation.py` | Simulering med höjdkarta |
| `cnccam/feedadapt.py` | Matning efter ingrepp (spånförtunning, fullt spår) |
| `cnccam/library.py`, `cnccam/gui/librarydialogs.py` | Egna material och maskiner |
| `cnccam/gerber.py` | Läser Gerber (RS-274X) och Excellon-borrfiler till Shapely-ytor |
| `cnccam/pcb.py`, `cnccam/gui/pcbdialog.py` | Kretskort: hitta lagren, skapa projekt och bearbetningar |
| `cnccam/jobs.py`, `cnccam/progress.py` | Generera: alla banor i en bakgrundstråd, förlopp och avbrott |
| `cnccam/model3d.py` | Läser STL (trimesh), placerar modellen och gör en höjdkarta |
| `cnccam/toolpath3d.py` | 3D-banor: grov- och finfräsning (SciPy) |
| `cnccam/stlpick.py` | Klick i 3D-modellen: stråle mot trianglar, fickor, hål, kanter och exakta djup |
| `cnccam/gui/view3d.py`, `cnccam/gui/stlclick.py` | 3D-vyn (klick, vyer, vändning) och menyn med förslag |
| `cnccam/materials.py` | Material och skärdata |
| `cnccam/strategies.py` | V-carve, fasning, spiralborrning, ramp, restmaterial |
| `cnccam/edges.py` | Mjuk in- och utkörning (båge) och hörnfrigång (dogbone/T-bone) |
| `cnccam/clamps.py`, `cnccam/gui/clampdialog.py` | Spännjärn: klamptyper (klampbibliotek), avstånd, lyft över dem och krockvarning |
| `cnccam/nesting.py`, `cnccam/gui/nestdialog.py` | Placera många delar tätt (no-fit-polygoner) |
| `cnccam/autosave.py` | Automatisk sparning och återställning |
| `cnccam/selftest.py`, `packaging/` | Självtest och installationsprogrammen (byggs av GitHub Actions) |
| `cnccam/text.py` | Text till former (Qt-typsnitt) |
| `cnccam/gui/wizard.py` | Guiden |

Om 3D-beräkningen: planen var att använda OpenCAMLib, men det finns inga färdiga paket
för nyare Python-versioner, vilket skulle göra installationen krånglig. I stället görs
modellen om till en höjdkarta och verktyget "rullas" över den med SciPy (samma princip som
OpenCAMLibs drop-cutter, fast på ett rutnät på 0,1–0,2 mm). Det räcker gott för en 3018.
| `cnccam/gui/` | Gränssnittet (PySide6/Qt, pyqtgraph för 3D) |

Verktygsbiblioteket sparas i `~/.cnccam/tools.json`.

Python-paketet heter fortfarande `cnccam` internt, så att gamla projekt och
inställningar fungerar som förut.
