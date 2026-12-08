// Модуль об'єкта зовнішньої обробки «Обмін з програмою технолога» (1С:Підприємство 8.3.10+, звичайний
// застосунок). Код — англійським варіантом вбудованої мови, щоб не залежати від мови конфігуратора.
// Конфігурація 1С підприємства працює в режимі сумісності: JSONWriter, StrFind, StrSplit там недоступні, тому їх немає.
//
// Що робить (docs/1C.md, розділ «Надсилання з 1С»):
//   1. Збирає дані у форматі cakeerp-1c/1. Удень щогодини — легке: ціни, надходження, нормативи й ціни продажу
//      з дати останнього успішного обміну (файл стану) і лише ТМЦ, що в цих змінах трапилися. Вночі (перший
//      запуск доби з години NightHour, людей у базі немає) — важке: довідник ТМЦ повністю (з вагою, маркою,
//      групами й додатковими властивостями — серед них термін придатності), випуск за OutputMonths місяців з
//      регістру «Производство», зріз цін продажу. Перший обмін: усе, останні ціни й надходження за InitialDays днів.
//   2. Ділить дані на невеликі пакети (Chunk рядків у кожному: сервер приймає пакет за один запит) і кладе їх у
//      чергу — JSON-файли в папці QueueDir. Черга й є запасним шляхом: файл з неї можна завантажити вручну
//      в розділі «Обмін з 1С», якщо інтернету немає.
//   3. Надсилає файли черги по черзі POST-запитом по HTTPS (TLS — OpenSSL платформи, не Windows 7):
//      201/200 — файл переноситься в SentDir; 400 — пакет зіпсований, переноситься в ErrorDir; 401/503,
//      немає зв'язку, 5xx — пакет лишається в черзі, наступний запуск повторить (повтор безпечний:
//      сервер не імпортує той самий package_id двічі).
//   4. Кожен крок пише в журнал (LogFile).
//
// Запуск вручну: «Файл → Відкрити» в 1С:Підприємстві. Автообмін за розкладом — загальний модуль
// CakeTechExchangeModule.bsl (той самий код) і регламентне завдання: docs/1C.md, розділ «Автообмін за розкладом».
//
// Назви об'єктів і реквізитів конфігурації 1С підприємства 2.0.0 звірено в конфігураторі робочої бази 05.12.2026
// (docs/1C.md, розділ «Звірка з конфігурацією 1С»). Перед першим запуском — ТестПакета() (без надсилання).

#Region Settings

Function Settings() Export
	S = New Structure;
	S.Insert("Host", "cakeerp.example.com");   // сайт програми технолога (власний сервер Hetzner)
	S.Insert("Port", 443);
	S.Insert("Resource", "/api/integration/1c/push/");
	S.Insert("Token", "");                              // ONEC_PUSH_TOKEN з налаштувань програми або файл token.txt
	// Робоча папка: черга, журнал, стан, token.txt. Якщо її немає й створити не вдається (регламентне завдання
	// на сервері 1С без прав на диск C), усе йде в каталог тимчасових файлів — нічого готувати на сервері не треба.
	S.Insert("Dir", "C:\CakeTech\");
	S.Insert("Base", "");                               // підпис бази в журналі програми; порожньо — ім'я бази
	// Регламентне завдання працює лише в цих базах (через кому): копія робочої бази сама нічого не надсилає.
	S.Insert("JobBases", "T_Demo");   // ім'я бази на сервері (Ref), не назва у списку баз
	S.Insert("Timeout", 120);
	S.Insert("Proxy", Undefined);                       // New InternetProxy(True), якщо вихід через проксі
	// Нормативи мають вимір «Тип калькуляции» (перелічення ТипыКалькуляций): як і БюджетПроизводства, беремо
	// один тип — ім'я значення переліку (порожньо — усі). «Операцию» конфігурація не відбирає.
	S.Insert("NormsCalcType", "Тип1");
	// Пробна порція: скільки виробів з нормативами надіслати (0 — усі). Тоді йдуть лише ці вироби, їхні складові
	// й ціни на них; надходження не надсилаються, дата стану не записується.
	S.Insert("Limit", 0);
	// Рядків в одному пакеті: сервер обробляє пакет за один запит (до 60 с), тому пакети невеликі.
	S.Insert("Chunk", New Structure("items, prices, receipts, norm_products, norms, output, sale_prices, "
		+ "facts, defects, onec_costs, stock, analogs", 500, 1000, 100, 1000, 100, 1000, 1000, 1000, 1000, 1000, 1000,
		1000));
	// Ціни продажу готової продукції (типи цін через кому; порожньо — усі) і «Цена реализации» з картки ТМЦ.
	S.Insert("SalePriceTypes", "");
	// Випуск (регістр накопичення «Производство», обороти за місяць) — у нічному прогоні, за стільки місяців.
	S.Insert("OutputMonths", 12);
	// Нічний прогін (людей у базі немає): з цієї години перший запуск доби надсилає важке — увесь довідник ТМЦ,
	// випуск, зріз цін продажу. Удень щогодини — лише зміни з дати стану і ТМЦ, що в них трапилися.
	S.Insert("NightHour", 3);
	// Нічний прогін, дані виробництва для технолога: норма й факт витрат і брак — за FactMonths місяців,
	// собівартість 1С — за CostMonths місяців, залишки складників і замінники — зрізом.
	S.Insert("FactMonths", 3);
	S.Insert("CostMonths", 12);
	// Перевірка без запису: програма перевіряє пакети й показує звіт у журналі обміну, але нічого не змінює.
	// Для тестової копії бази (у робочій — False). Дата стану в цьому режимі не записується.
	S.Insert("DryRun", False);
	// Перший обмін (файла стану ще немає): ціни — лише останні, надходження — за стільки днів.
	S.Insert("InitialDays", 90);
	Dir = WorkDir(S.Dir);
	S.Insert("TokenFile", Dir + "token.txt");           // токен одним рядком; читається, якщо Token порожній
	S.Insert("QueueDir", Dir + "queue\");
	S.Insert("SentDir", Dir + "sent\");
	S.Insert("ErrorDir", Dir + "error\");
	S.Insert("LogFile", Dir + "exchange.log");
	S.Insert("StateFile", Dir + "state.txt");
	S.Insert("FullFile", Dir + "full.txt");             // дата останнього нічного (повного) прогону
	Return S;
EndFunction

// Папка з налаштувань, якщо в неї можна писати; інакше — підпапка каталогу тимчасових файлів.
Function WorkDir(Dir)
	Try
		CreateDirectory(Dir);
		WriteText(Dir + "probe.tmp", "");
		DeleteFiles(Dir + "probe.tmp");
		Return Dir;
	Except
		Temp = TempFilesDir() + "CakeTech\";
		CreateDirectory(Temp);
		Return Temp;
	EndTry;
EndFunction

// Ідентифікатори об'єктів конфігурації 1С підприємства 2.0.0 (звірено в конфігураторі 05.12.2026).
Function MetadataNames()
	M = New Structure;
	M.Insert("Items", "Catalog.ТМЦ");
	M.Insert("Prices", "InformationRegister.ЦеныНоменклатуры");
	M.Insert("Receipts", "Document.ПриходнаяНакладная");
	M.Insert("ReceiptLines", "Document.ПриходнаяНакладная.Товар");
	M.Insert("Norms", "InformationRegister.НормативыПоТМЦ");
	M.Insert("ItemProps", "Catalog.ТМЦ.ДопСвойства");
	M.Insert("Output", "AccumulationRegister.Производство");
	M.Insert("Facts", "Document.ПриемныйГПиП.Товар");          // факт і норма витрат складників
	M.Insert("FactOutput", "Document.ПриемныйГПиП.ГПиП");       // випуск і брак з причиною
	M.Insert("WriteOffs", "Document.СписаниеТМЦ.Товар");
	M.Insert("Costs", "Document.ФактПроизводственнойСебестоимости");
	M.Insert("Stock", "AccumulationRegister.Остатки");
	M.Insert("Analogs", "InformationRegister.АналогиНоменклатуры");
	Return M;
EndFunction

#EndRegion

#Region Entry

// Повний цикл: зібрати пакет → черга → надіслати чергу. Повертає True, якщо черга порожня.
Function RunExchange() Export
	S = Settings();
	EnsureDirs(S);
	Since = ReadState(S);
	Started = CurrentDate();
	Try
		Full = FullRun(Since, S);
		Parts = BuildPackages(Since, S, Full);
		Number = 0;
		For Each Part In Parts Do
			Number = Number + 1;
			Enqueue(Part, Number, S);
		EndDo;
		If S.Limit = 0 And Not S.DryRun Then
			WriteState(S, Started);
			If Full Then
				WriteText(S.FullFile, XMLString(Started));
			EndIf;
		EndIf;
	Except
		WriteLog(S, "ERROR build: " + ErrorDescription());
		Return False;
	EndTry;
	Return SendQueue(S);
EndFunction

// Перевірка без надсилання: пакет у файл поруч із журналом, щоб подивитися його очима.
Procedure TestPackage() Export
	S = Settings();
	EnsureDirs(S);
	WriteText(S.LogFile + ".test.json", ToJSON(BuildPackages(Date(1, 1, 1), S, True)));
	WriteLog(S, "test package written");
EndProcedure

#EndRegion

#Region Package

// Усі пакети одного обміну в порядку надсилання: ТМЦ → ціни → надходження → перелік продукцій з нормативами →
// нормативи → випуск. Перелік продукцій іде окремо, щоб програма створила рецептури наперед: тоді напівфабрикат
// знаходиться, навіть якщо його норматив потрапив у пізніший пакет.
Function BuildPackages(Since, S, Full)
	Refs = ?(S.Limit > 0, New Array, Undefined);   // ТМЦ пробної порції; Undefined — усі
	Norms = QueryNorms(Since, S, Refs);
	ItemRefs = Refs;
	If Refs = Undefined And Not Full Then
		ItemRefs = ChangedItems(Since);                // удень — лише ТМЦ зі змін, не весь довідник
	EndIf;
	Products = New Array;
	For Each Norm In Norms Do
		Products.Add(New Structure("product_guid, product_name", Norm.product_guid, Norm.product_name));
	EndDo;
	Parts = New Array;
	AddParts(Parts, "items", QueryItems(ItemRefs, S), S);
	AddParts(Parts, "prices", QueryPrices(Since, Refs, S), S);
	If Refs = Undefined Then
		Initial = CurrentDate() - S.InitialDays * 86400;
		AddParts(Parts, "receipts", QueryReceipts(?(Since = Date(1, 1, 1), Initial, Since)), S);
	EndIf;
	AddParts(Parts, "norm_products", Products, S);
	AddParts(Parts, "norms", Norms, S);
	If Refs = Undefined Then
		If Full Then
			AddParts(Parts, "output", QueryOutput(S), S);
			// Дані виробництва для технолога: кожна вибірка окремо, щоб помилка однієї не зупиняла обмін.
			Try
				AddParts(Parts, "facts", QueryFacts(S), S);
			Except
				WriteLog(S, "ERROR facts: " + ErrorDescription());
			EndTry;
			Try
				AddParts(Parts, "defects", QueryDefects(S), S);
			Except
				WriteLog(S, "ERROR defects: " + ErrorDescription());
			EndTry;
			Try
				AddParts(Parts, "onec_costs", QueryCosts(S), S);
			Except
				WriteLog(S, "ERROR onec_costs: " + ErrorDescription());
			EndTry;
			Try
				AddParts(Parts, "stock", QueryStock(S), S);
			Except
				WriteLog(S, "ERROR stock: " + ErrorDescription());
			EndTry;
			Try
				AddParts(Parts, "analogs", QueryAnalogs(S), S);
			Except
				WriteLog(S, "ERROR analogs: " + ErrorDescription());
			EndTry;
		EndIf;
		AddParts(Parts, "sale_prices", QuerySalePrices(Since, S, Full), S);
	EndIf;
	Return Parts;
EndFunction

Procedure AddParts(Parts, Section, Rows, S)
	Part = Undefined;
	For Each Row In Rows Do
		If Part = Undefined Or Part[Section].Count() >= S.Chunk[Section] Then
			Part = New Structure;
			Part.Insert("format", "cakeerp-1c/1");
			Part.Insert("package_id", String(New UUID));
			Part.Insert("base", BaseName(S));
			Part.Insert("created", XMLString(CurrentDate()));
			If S.DryRun Then
				Part.Insert("dry_run", True);
			EndIf;
			Part.Insert(Section, New Array);
			Parts.Add(Part);
		EndIf;
		Part[Section].Add(Row);
	EndDo;
EndProcedure

// Ім'я бази з рядка з'єднання (Ref="…"), якщо підпис не задано в налаштуваннях.
Function BaseName(S)
	If Not IsBlankString(S.Base) Then
		Return S.Base;
	EndIf;
	Text = InfoBaseConnectionString();
	Pos = Find(Text, "Ref=""");
	If Pos = 0 Then
		Return "file";
	EndIf;
	Text = Mid(Text, Pos + 5);
	Return Left(Text, Find(Text, """") - 1);
EndFunction

Function QueryItems(Refs, S)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT
	|	T.Ref AS Ref, T.Description AS Name, T.Code AS Code, T.Parent.Description AS GroupName,
	|	ISNULL(T.Parent.Parent.Description, """") AS Group2, ISNULL(T.Parent.Parent.Parent.Description, """") AS Group3,
	|	T.БазЕдиница.Description AS Unit, T.ЕАН AS Ean, T.Вес AS Weight, T.Марка AS Brand, " + NormFlags("T.Ref") + "
	|FROM
	|	" + M.Items + " AS T
	|WHERE
	|	NOT T.IsFolder AND " + Alive("T.Ref") + " AND (&All OR T.Ref IN (&Refs))";
	SetItemParameters(Q, Refs, S);
	Props = QueryItemProps(Refs);
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		Row = New Structure;
		Row.Insert("guid", String(Selection.Ref.UUID()));
		Row.Insert("name", Selection.Name);
		Row.Insert("code", TrimAll(Selection.Code));
		Row.Insert("group", String(Selection.GroupName));
		Row.Insert("unit", Lower(TrimAll(String(Selection.Unit))));
		Row.Insert("kind", ItemKind(String(Selection.GroupName), Selection.HasNorms, Selection.IsComponent));
		Row.Insert("ean", TrimAll(String(Selection.Ean)));
		Row.Insert("mass_kg", Selection.Weight);                 // реквізит «Вес»: маса 1 шт, кг
		Row.Insert("brand", TrimAll(String(Selection.Brand)));   // «Марка»: лінійка (ОПТ торт, Еклери…)
		Path = String(Selection.GroupName);                       // групи ТМЦ знизу вгору: мережа СТМ, «Знято з виробництва»
		If Selection.Group2 <> "" Then
			Path = Selection.Group2 + " / " + Path;
		EndIf;
		If Selection.Group3 <> "" Then
			Path = Selection.Group3 + " / " + Path;
		EndIf;
		Row.Insert("group_path", Path);
		// Реквізиту терміну придатності в ТМЦ немає: його ведуть у додаткових властивостях («Срок годности, часы»,
		// «Срок годности, дни»), тому надсилаються всі властивості, а термін знаходить програма.
		ItemProps = Props.Get(Selection.Ref);
		Row.Insert("props", ?(ItemProps = Undefined, New Array, ItemProps));
		Result.Add(Row);
	EndDo;
	Return Result;
EndFunction

// Додаткові властивості ТМЦ (таблична частина «ДопСвойства»): відповідність ТМЦ → масив {name, value}.
Function QueryItemProps(Refs)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT
	|	P.Ref AS Ref, P.Свойство AS Prop, P.Значение AS Value
	|FROM
	|	" + M.ItemProps + " AS P
	|WHERE
	|	NOT P.Ref.IsFolder AND (&All OR P.Ref IN (&Refs))";
	Q.SetParameter("All", Refs = Undefined);
	Q.SetParameter("Refs", ?(Refs = Undefined, New Array, Refs));
	Result = New Map;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		Value = Selection.Value;
		If TypeOf(Value) = Type("Number") Then
			Text = Format(Value, "NDS=.; NG=0; NZ=0");             // без пробілів між тисячами
		Else
			Text = TrimAll(String(Value));
		EndIf;
		Name = TrimAll(String(Selection.Prop));
		If Name = "" Or Text = "" Then
			Continue;
		EndIf;
		List = Result.Get(Selection.Ref);
		If List = Undefined Then
			List = New Array;
			Result.Insert(Selection.Ref, List);
		EndIf;
		List.Add(New Structure("name, value", Name, Text));
	EndDo;
	Return Result;
EndFunction

// Поля запиту: чи має ТМЦ власний норматив (HasNorms) і чи входить у чужий норматив як складова (IsComponent).
Function NormFlags(Field)
	M = MetadataNames();
	Return "CASE WHEN " + Field + " IN (SELECT N.Продукция FROM " + M.Norms + " AS N
	|		WHERE &AnyCalcType OR N.ТипКалькуляции = &CalcType) THEN TRUE ELSE FALSE END AS HasNorms,
	|	CASE WHEN " + Field + " IN (SELECT N.ТМЦ FROM " + M.Norms + " AS N) THEN TRUE ELSE FALSE END AS IsComponent";
EndFunction

// ТМЦ, які йдуть у програму: не позначені на вилучення, а позначені — лише якщо ще стоять у нормативах (такі
// складові досі в рецептурах). Однаковий відбір для ТМЦ і цін: ціна без ТМЦ у пакеті програмі ні до чого.
Function Alive(Field)
	M = MetadataNames();
	Return "(NOT " + Field + ".DeletionMark
	|		OR " + Field + " IN (SELECT N.ТМЦ FROM " + M.Norms + " AS N)
	|		OR " + Field + " IN (SELECT N.Продукция FROM " + M.Norms + " AS N))";
EndFunction

Procedure SetItemParameters(Q, Refs, S)
	Q.SetParameter("All", Refs = Undefined);
	Q.SetParameter("Refs", ?(Refs = Undefined, New Array, Refs));
	Q.SetParameter("AnyCalcType", IsBlankString(S.NormsCalcType));
	Q.SetParameter("CalcType", ?(IsBlankString(S.NormsCalcType), Undefined, Enums.ТипыКалькуляций[S.NormsCalcType]));
EndProcedure

// Вид для програми за групою ТМЦ: пакування, готова продукція або сировина (напівфабрикати — теж PRODUCT:
// їхні рецептури приходять у нормативах). Виріб або напівфабрикат без власного норматива, який входить у чужий
// норматив, — покупний: для програми це сировина з ціною.
Function ItemKind(GroupName, HasNorms, IsComponent)
	G = Lower(GroupName);
	// Назви груп у базі можуть бути українською або російською — перевіряються обидва варіанти.
	If Find(G, "упак") > 0 Or Find(G, "плівк") > 0 Or Find(G, "пленк") > 0 Or Find(G, "етикет") > 0
		Or Find(G, "этикет") > 0 Then
		Return "PACK";
	ElsIf Find(G, "готов") > 0 Or Find(G, "напівфаб") > 0 Or Find(G, "полуфаб") > 0 Then
		Return ?(IsComponent And Not HasNorms, "RAW", "PRODUCT");
	EndIf;
	Return "RAW";
EndFunction

// Ціни виробів і напівфабрикатів не надсилаються: їхню собівартість програма рахує з рецептури.
Function QueryPrices(Since, Refs, S)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT
	|	T.Period AS Period, T.ТМЦ AS Item, T.ТипЦен.Description AS PriceType, T.Цена AS Price,
	|	T.ЕдиницаИзмерения AS Unit,
	|	T.ТМЦ.Parent.Description AS GroupName, " + NormFlags("T.ТМЦ") + "
	|FROM
	|	" + M.Prices + ?(Since = Date(1, 1, 1), ".SliceLast", "") + " AS T
	|WHERE
	|	T.Period >= &Since AND NOT T.ТМЦ.IsFolder AND " + Alive("T.ТМЦ") + " AND (&All OR T.ТМЦ IN (&Refs))";
	Q.SetParameter("Since", Since);
	SetItemParameters(Q, Refs, S);
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		If ItemKind(String(Selection.GroupName), Selection.HasNorms, Selection.IsComponent) = "PRODUCT" Then
			Continue;
		EndIf;
		Row = New Structure;
		Row.Insert("item_guid", String(Selection.Item.UUID()));
		Row.Insert("date", Format(Selection.Period, "DF=yyyy-MM-dd"));
		Row.Insert("price_type", String(Selection.PriceType));
		Row.Insert("price", Selection.Price);
		// одиниця, у якій задано ціну (рядок, будь-який тип реквізиту): ціна в іншій одиниці перевіряється в програмі
		Row.Insert("unit", Lower(TrimAll(String(Selection.Unit))));
		Result.Add(Row);
	EndDo;
	Return Result;
EndFunction

// Ціни продажу виробів (готова продукція з власним нормативом): для маржі в програмі технолога. Нічний прогін
// (і перший обмін) — останні ціни всіх виробів, удень — зміни з Since. «ЦенаВключаетНДС» типу ціни йде
// як vat_included: програма знімає ПДВ, бо собівартість без ПДВ. «Цена реализации» з картки ТМЦ — окремим типом.
Function QuerySalePrices(Since, S, Full)
	M = MetadataNames();
	Types = New Array;
	For Each Name In SplitList(S.SalePriceTypes) Do
		Types.Add(Name);
	EndDo;
	Q = New Query;
	Q.Text =
	"SELECT
	|	T.Period AS Period, T.ТМЦ AS Item, T.ТипЦен.Description AS PriceType, T.Цена AS Price,
	|	T.ЕдиницаИзмерения AS Unit, T.ТМЦ.БазЕдиница.Description AS BaseUnit,
	|	T.ТипЦен.ЦенаВключаетНДС AS Vat, T.ТМЦ.Parent.Description AS GroupName, " + NormFlags("T.ТМЦ") + "
	|FROM
	|	" + M.Prices + ?(Full, ".SliceLast", "") + " AS T
	|WHERE
	|	T.Period >= &Since AND NOT T.ТМЦ.IsFolder AND NOT T.ТМЦ.DeletionMark
	|	AND (&AllTypes OR T.ТипЦен.Description IN (&Types)) AND " + WithNorms("T.ТМЦ");
	Q.SetParameter("Since", ?(Full, Date(1, 1, 1), Since));
	Q.SetParameter("AllTypes", Types.Count() = 0);
	Q.SetParameter("Types", Types);
	SetItemParameters(Q, Undefined, S);
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		If Not Selection.HasNorms Then
			Continue;
		EndIf;
		Unit = Lower(TrimAll(String(Selection.Unit)));
		If Unit = "" Then
			Unit = Lower(TrimAll(String(Selection.BaseUnit)));
		EndIf;
		Row = New Structure;
		Row.Insert("item_guid", String(Selection.Item.UUID()));
		Row.Insert("date", Format(Selection.Period, "DF=yyyy-MM-dd"));
		Row.Insert("price_type", String(Selection.PriceType));
		Row.Insert("price", Selection.Price);
		Row.Insert("unit", Unit);
		Row.Insert("vat_included", Selection.Vat = True);
		Result.Add(Row);
	EndDo;
	If Full Then
		// «Цена реализации» з картки ТМЦ: дати в неї немає, тому сьогоднішня (програма не дублює незмінну ціну).
		Q = New Query;
		Q.Text =
		"SELECT
		|	T.Ref AS Item, T.ЦенаРеализации AS Price, T.БазЕдиница.Description AS Unit, T.Parent.Description AS GroupName,
		|	" + NormFlags("T.Ref") + "
		|FROM
		|	" + M.Items + " AS T
		|WHERE
		|	NOT T.IsFolder AND NOT T.DeletionMark AND T.ЦенаРеализации > 0 AND " + WithNorms("T.Ref");
		SetItemParameters(Q, Undefined, S);
		Selection = Q.Execute().Select();
		Today = Format(CurrentDate(), "DF=yyyy-MM-dd");
		While Selection.Next() Do
			If Not Selection.HasNorms Then
				Continue;
			EndIf;
			Row = New Structure;
			Row.Insert("item_guid", String(Selection.Item.UUID()));
			Row.Insert("date", Today);
			Row.Insert("price_type", "Ціна реалізації (картка ТМЦ)");
			Row.Insert("price", Selection.Price);
			Row.Insert("unit", Lower(TrimAll(String(Selection.Unit))));
			Result.Add(Row);
		EndDo;
	EndIf;
	WriteLog(S, "sale prices " + Format(Result.Count(), "NZ=0; NG=0"));
	Return Result;
EndFunction

// Норма й факт витрат складників на виріб за місяць («Приемный ГПиП», таблиця «Товар»): у базовій одиниці ТМЦ.
Function QueryFacts(S)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT
	|	BEGINOFPERIOD(T.Ref.Date, MONTH) AS Month, T.Продукция AS Product, T.ТМЦ AS Item,
	|	T.ТМЦ.Description AS ItemName, T.ТМЦ.БазЕдиница.Description AS Unit,
	|	SUM(T.Кво) AS Qty, SUM(T.КвоНорм) AS Norm, SUM(T.КвоОтходов) AS Waste, SUM(T.КвоБрака) AS Defect
	|FROM
	|	" + M.Facts + " AS T
	|WHERE
	|	T.Ref.Posted AND T.Ref.Date >= &Start
	|GROUP BY
	|	BEGINOFPERIOD(T.Ref.Date, MONTH), T.Продукция, T.ТМЦ, T.ТМЦ.Description, T.ТМЦ.БазЕдиница.Description";
	Q.SetParameter("Start", BegOfMonth(AddMonth(CurrentDate(), -(S.FactMonths - 1))));
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		If Not ValueIsFilled(Selection.Product) Or Not ValueIsFilled(Selection.Item) Then
			Continue;
		EndIf;
		Row = New Structure;
		Row.Insert("product_guid", String(Selection.Product.UUID()));
		Row.Insert("month", Format(Selection.Month, "DF=yyyy-MM"));
		Row.Insert("item_guid", String(Selection.Item.UUID()));
		Row.Insert("item_name", TrimAll(String(Selection.ItemName)));
		Row.Insert("unit", Lower(TrimAll(String(Selection.Unit))));
		Row.Insert("qty", Selection.Qty);
		Row.Insert("norm_qty", Selection.Norm);
		Row.Insert("waste_qty", Selection.Waste);
		Row.Insert("defect_qty", Selection.Defect);
		Result.Add(Row);
	EndDo;
	WriteLog(S, "facts " + Format(Result.Count(), "NZ=0; NG=0"));
	Return Result;
EndFunction

// Брак виробу за місяць з причиною: брак у виробництві («Приемный ГПиП», «КвоБрак», «ПричинаБрака») і списання
// готової продукції («СписаниеТМЦ», «ВидЗатрат» — причина), лише вироби з нормативами.
Function QueryDefects(S)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT
	|	BEGINOFPERIOD(T.Ref.Date, MONTH) AS Month, T.Продукция AS Product, T.ПричинаБрака AS Reason,
	|	""PRODUCTION"" AS Source, SUM(T.КвоБрак) AS Qty
	|FROM
	|	" + M.FactOutput + " AS T
	|WHERE
	|	T.Ref.Posted AND T.Ref.Date >= &Start
	|GROUP BY
	|	BEGINOFPERIOD(T.Ref.Date, MONTH), T.Продукция, T.ПричинаБрака
	|HAVING
	|	SUM(T.КвоБрак) <> 0
	|
	|UNION ALL
	|
	|SELECT
	|	BEGINOFPERIOD(T.Ref.Date, MONTH), T.ТМЦ, T.ВидЗатрат, ""WRITEOFF"", SUM(T.БазКво)
	|FROM
	|	" + M.WriteOffs + " AS T
	|WHERE
	|	T.Ref.Posted AND T.Ref.Date >= &Start AND " + WithNorms("T.ТМЦ") + "
	|GROUP BY
	|	BEGINOFPERIOD(T.Ref.Date, MONTH), T.ТМЦ, T.ВидЗатрат
	|HAVING
	|	SUM(T.БазКво) <> 0";
	Q.SetParameter("Start", BegOfMonth(AddMonth(CurrentDate(), -(S.FactMonths - 1))));
	SetItemParameters(Q, Undefined, S);
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		If Not ValueIsFilled(Selection.Product) Then
			Continue;
		EndIf;
		Result.Add(New Structure("product_guid, month, source, reason, qty", String(Selection.Product.UUID()),
			Format(Selection.Month, "DF=yyyy-MM"), Selection.Source, TrimAll(String(Selection.Reason)), Selection.Qty));
	EndDo;
	WriteLog(S, "defects " + Format(Result.Count(), "NZ=0; NG=0"));
	Return Result;
EndFunction

// Собівартість виробу за місяць, як її рахує 1С («ФактПроизводственнойСебестоимости», таблиці виробів і
// напівфабрикатів): суми за місяць і випуск; на одиницю ділить програма.
Function QueryCosts(S)
	M = MetadataNames();
	Fields =
	"BEGINOFPERIOD(T.Ref.Date, MONTH) AS Month, T.Продукция AS Product, T.Кво AS Qty, T.СуммаЗатрат AS Total,
	|	T.СырьеИМатериалы AS Materials, T.ЗП AS Labour, T.Энергозатраты AS Energy,
	|	T.ИтогоПеременныеЗатраты AS Variable, T.ИтогоПостоянныеЗатраты AS Fixed";
	Q = New Query;
	Q.Text =
	"SELECT
	|	U.Month AS Month, U.Product AS Product, U.Product.БазЕдиница.Description AS Unit, SUM(U.Qty) AS Qty,
	|	SUM(U.Total) AS Total, SUM(U.Materials) AS Materials, SUM(U.Labour) AS Labour, SUM(U.Energy) AS Energy,
	|	SUM(U.Variable) AS Variable, SUM(U.Fixed) AS Fixed
	|FROM
	|	(SELECT " + Fields + " FROM " + M.Costs + ".БюджетПроизводства AS T
	|		WHERE NOT T.Ref.DeletionMark AND T.Ref.Date >= &Start
	|	UNION ALL
	|	SELECT " + Fields + " FROM " + M.Costs + ".БюджетПроизводстваПФ AS T
	|		WHERE NOT T.Ref.DeletionMark AND T.Ref.Date >= &Start) AS U
	|GROUP BY
	|	U.Month, U.Product, U.Product.БазЕдиница.Description";
	Q.SetParameter("Start", BegOfMonth(AddMonth(CurrentDate(), -(S.CostMonths - 1))));
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		If Not ValueIsFilled(Selection.Product) Then
			Continue;
		EndIf;
		Row = New Structure;
		Row.Insert("product_guid", String(Selection.Product.UUID()));
		Row.Insert("month", Format(Selection.Month, "DF=yyyy-MM"));
		Row.Insert("unit", Lower(TrimAll(String(Selection.Unit))));
		Row.Insert("qty", Selection.Qty);
		Row.Insert("sum", Selection.Total);
		Row.Insert("materials", Selection.Materials);
		Row.Insert("labour", Selection.Labour);
		Row.Insert("energy", Selection.Energy);
		Row.Insert("variable", Selection.Variable);
		Row.Insert("fixed", Selection.Fixed);
		Result.Add(Row);
	EndDo;
	WriteLog(S, "onec_costs " + Format(Result.Count(), "NZ=0; NG=0"));
	Return Result;
EndFunction

// Залишок на всіх складах (регістр «Остатки») для ТМЦ, що входять у нормативи як складові: і нульовий, щоб
// програма не показувала вчорашній залишок.
Function QueryStock(S)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT
	|	I.Ref AS Item, ISNULL(B.Qty, 0) AS Qty
	|FROM
	|	" + M.Items + " AS I
	|	LEFT JOIN (SELECT R.ТМЦ AS Item, SUM(R.КвоBalance) AS Qty FROM " + M.Stock + ".Balance AS R
	|		GROUP BY R.ТМЦ) AS B
	|	ON B.Item = I.Ref
	|WHERE
	|	NOT I.IsFolder AND I.Ref IN (SELECT N.ТМЦ FROM " + M.Norms + " AS N)";
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		Result.Add(New Structure("item_guid, qty", String(Selection.Item.UUID()), Selection.Qty));
	EndDo;
	WriteLog(S, "stock " + Format(Result.Count(), "NZ=0; NG=0"));
	Return Result;
EndFunction

// Замінники сировини (регістр «Аналоги номенклатуры», останній зріз): чим замінити ТМЦ і в якій пропорції.
Function QueryAnalogs(S)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT
	|	A.Номенклатура AS Item, A.Аналог AS Analog, A.Продукция AS Product, PRESENTATION(A.Продукция) AS ProductName,
	|	A.Количество AS Qty, A.КоличествоАналога AS AnalogQty, A.Приоритет AS Priority, A.ПроцентБракаАналога AS Waste
	|FROM
	|	" + M.Analogs + ".SliceLast AS A";
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		If Not ValueIsFilled(Selection.Item) Or Not ValueIsFilled(Selection.Analog) Then
			Continue;
		EndIf;
		Row = New Structure;
		Row.Insert("item_guid", String(Selection.Item.UUID()));
		Row.Insert("analog_guid", String(Selection.Analog.UUID()));
		Row.Insert("product_guid", ?(ValueIsFilled(Selection.Product), String(Selection.Product.UUID()), ""));
		Row.Insert("product_name", TrimAll(String(Selection.ProductName)));
		Row.Insert("qty", Selection.Qty);
		Row.Insert("analog_qty", Selection.AnalogQty);
		Row.Insert("priority", Selection.Priority);
		Row.Insert("waste_pct", Selection.Waste);
		Result.Add(Row);
	EndDo;
	WriteLog(S, "analogs " + Format(Result.Count(), "NZ=0; NG=0"));
	Return Result;
EndFunction

// Нічний (повний) прогін: перший обмін, або перший запуск доби з години NightHour, коли повного ще не було.
Function FullRun(Since, S)
	If Since = Date(1, 1, 1) Then
		Return True;
	EndIf;
	Last = Date(1, 1, 1);
	F = New File(S.FullFile);
	If F.Exist() Then
		Text = TrimAll(ReadText(S.FullFile));
		If Text <> "" Then
			Last = XMLValue(Type("Date"), Text);
		EndIf;
	EndIf;
	Return BegOfDay(Last) < BegOfDay(CurrentDate()) And Hour(CurrentDate()) >= S.NightHour;
EndFunction

// ТМЦ, що трапились у змінах з Since (ціни, надходження, нормативи): удень надсилаються лише вони, щоб ціна
// нової ТМЦ не відкидалася як «ТМЦ не завантажено». Один легкий запит з відбором за періодом.
Function ChangedItems(Since)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT T.ТМЦ AS Item FROM " + M.Prices + " AS T WHERE T.Period >= &Since
	|UNION
	|SELECT T.ТМЦ FROM " + M.ReceiptLines + " AS T WHERE T.Ref.Date >= &Since
	|UNION
	|SELECT T.ТМЦ FROM " + M.Norms + " AS T WHERE T.Period >= &Since
	|UNION
	|SELECT T.Продукция FROM " + M.Norms + " AS T WHERE T.Period >= &Since";
	Q.SetParameter("Since", Since);
	Return Q.Execute().Unload().UnloadColumn("Item");
EndFunction

// Умова запиту: ТМЦ має власний норматив (виріб чи НФ) — відбір у самій 1С, щоб не читати ціни сировини.
Function WithNorms(Field)
	M = MetadataNames();
	Return Field + " IN (SELECT N.Продукция FROM " + M.Norms + " AS N WHERE &AnyCalcType OR N.ТипКалькуляции = &CalcType)";
EndFunction

// Рядок «а, б, в» → масив непорожніх значень без пробілів по краях (StrSplit у режимі сумісності недоступний).
Function SplitList(Text)
	Result = New Array;
	Rest = Text;
	While Rest <> "" Do
		Pos = Find(Rest, ",");
		If Pos = 0 Then
			Part = Rest;
			Rest = "";
		Else
			Part = Left(Rest, Pos - 1);
			Rest = Mid(Rest, Pos + 1);
		EndIf;
		Part = TrimAll(Part);
		If Part <> "" Then
			Result.Add(Part);
		EndIf;
	EndDo;
	Return Result;
EndFunction

Function QueryReceipts(Since)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT
	|	T.Ref AS Ref, T.Ref.Number AS Number, T.Ref.Date AS Date, T.Ref.Клиент.Description AS Supplier,
	|	T.ТМЦ AS Item, T.БазКво AS Qty, T.СуммаБезНДС AS Sum
	|FROM
	|	" + M.ReceiptLines + " AS T
	|WHERE
	|	T.Ref.Posted AND T.Ref.Date >= &Since
	|ORDER BY
	|	T.Ref.Date";
	Q.SetParameter("Since", Since);
	Docs = New Map;
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		Doc = Docs.Get(Selection.Ref);
		If Doc = Undefined Then
			Doc = New Structure("guid, number, date, supplier, lines", String(Selection.Ref.UUID()),
				TrimAll(Selection.Number), Format(Selection.Date, "DF=yyyy-MM-dd"), String(Selection.Supplier), New Array);
			Docs.Insert(Selection.Ref, Doc);
			Result.Add(Doc);
		EndIf;
		Doc.lines.Add(New Structure("item_guid, qty, sum", String(Selection.Item.UUID()), Selection.Qty, Selection.Sum));
	EndDo;
	Return Result;
EndFunction

// Випуск за місяць: обороти регістру накопичення «Производство» (Приемный акт, Приемный ГПиП, Сортировка ГП…)
// по продукції, у базовій одиниці ТМЦ, за OutputMonths місяців — лише в нічному прогоні. Програма перезаписує
// місяць виробу цілком.
Function QueryOutput(S)
	M = MetadataNames();
	Start = BegOfMonth(AddMonth(CurrentDate(), -(S.OutputMonths - 1)));
	Q = New Query;
	Q.Text =
	"SELECT
	|	P.Period AS Period, P.Продукция AS Product, P.Продукция.БазЕдиница.Description AS Unit,
	|	SUM(P.КвоTurnover) AS Qty
	|FROM
	|	" + M.Output + ".Turnovers(&Start, , Month, ) AS P
	|WHERE
	|	NOT P.Продукция.IsFolder
	|GROUP BY
	|	P.Period, P.Продукция, P.Продукция.БазЕдиница.Description
	|HAVING
	|	SUM(P.КвоTurnover) <> 0";
	Q.SetParameter("Start", Start);
	Result = New Array;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		Result.Add(New Structure("product_guid, month, qty, unit", String(Selection.Product.UUID()),
			Format(Selection.Period, "DF=yyyy-MM"), Selection.Qty, Lower(TrimAll(String(Selection.Unit)))));
	EndDo;
	WriteLog(S, "output rows " + Format(Result.Count(), "NZ=0; NG=0") + " from " + Format(Start, "DF=yyyy-MM-dd"));
	Return Result;
EndFunction

// Нормативи: для кожної продукції, у якої щось змінилося з дати Since, — останній зріз повністю.
// Надсилаються сирі значення «Кво» (qty), «Коэффициент» (coefficient) і «КоэффициентБрака» (waste_pct, це
// «Процент брака,%»); норму з них рахує програма так само, як БюджетПроизводства.ЗаполнитьНормы():
// Кво / Коэффициент, брак зверху. «Формула» обчислюється тут, у 1С (їй потрібні параметри П1–П12 з регістру
// «Значения параметров»), і йде як formula_qty; невдала формула — у журнал, formula_qty не надсилається.
Function QueryNorms(Since, S, Refs)
	M = MetadataNames();
	Q = New Query;
	Q.Text =
	"SELECT DISTINCT " + ?(S.Limit > 0, "TOP " + Format(S.Limit, "NG=0") + " ", "") + "T.Продукция AS Product
	|INTO Changed
	|FROM " + M.Norms + " AS T
	|WHERE T.Period >= &Since AND (&AnyCalcType OR T.ТипКалькуляции = &CalcType)
	|;
	|SELECT
	|	N.Продукция AS Product, N.Продукция.Description AS ProductName,
	|	N.Продукция.БазЕдиница.Description AS Unit, N.Продукция.Вес AS Weight, N.Period AS Period,
	|	N.ТМЦ AS Item, N.Кво AS Qty, N.Коэффициент AS Coef, N.Формула AS Formula, N.КоэффициентБрака AS Waste
	|FROM
	|	" + M.Norms + ".SliceLast(, Продукция IN (SELECT Product FROM Changed)) AS N
	|WHERE
	|	(N.Кво <> 0 OR N.Коэффициент <> 0 OR N.Формула <> """")
	|	AND (&AnyCalcType OR N.ТипКалькуляции = &CalcType)
	|ORDER BY
	|	N.Продукция";
	Q.SetParameter("Since", Since);
	Q.SetParameter("AnyCalcType", IsBlankString(S.NormsCalcType));
	Q.SetParameter("CalcType", ?(IsBlankString(S.NormsCalcType), Undefined, Enums.ТипыКалькуляций[S.NormsCalcType]));
	Result = New Array;
	Current = Undefined;
	Norm = Undefined;
	Selection = Q.Execute().Select();
	While Selection.Next() Do
		If Selection.Product <> Current Then
			Current = Selection.Product;
			Norm = New Structure;
			Norm.Insert("product_guid", String(Current.UUID()));
			Norm.Insert("product_name", Selection.ProductName);
			Norm.Insert("unit", Lower(TrimAll(String(Selection.Unit))));
			Norm.Insert("piece_mass_kg", Selection.Weight);
			Norm.Insert("date", Format(Selection.Period, "DF=yyyy-MM-dd"));
			Norm.Insert("lines", New Array);
			Result.Add(Norm);
			If Refs <> Undefined Then
				Refs.Add(Current);
			EndIf;
		EndIf;
		If Refs <> Undefined Then
			Refs.Add(Selection.Item);
		EndIf;
		Line = New Structure("item_guid, qty, coefficient, waste_pct", String(Selection.Item.UUID()), Selection.Qty,
			Selection.Coef, Selection.Waste);
		If Not IsBlankString(Selection.Formula) Then
			FormulaQty = EvalFormula(TrimAll(Selection.Formula), S);
			If FormulaQty <> Undefined Then
				Line.Insert("formula_qty", FormulaQty);
			EndIf;
		EndIf;
		Norm.lines.Add(Line);
	EndDo;
	Return Result;
EndFunction

// Обчислює «Формулу» норматива так само, як конфігурація: Выполнить("Норма = " + Формула) з параметрами П1–П12
// з регістру «Значения параметров» на кінець поточного дня. Невдача — запис у журнал і Undefined.
Function EvalFormula(Formula, S)
	Params = InformationRegisters.ЗначенияПараметров.GetLast(EndOfDay(CurrentDate()));
	П1 = Params.Параметр1; П2 = Params.Параметр2; П3 = Params.Параметр3; П4 = Params.Параметр4;
	П5 = Params.Параметр5; П6 = Params.Параметр6; П7 = Params.Параметр7; П8 = Params.Параметр8;
	П9 = Params.Параметр9; П10 = Params.Параметр10; П11 = Params.Параметр11; П12 = Params.Параметр12;
	Норма = Undefined;
	Try
		Execute("Норма = " + Formula);
	Except
		WriteLog(S, "formula failed: " + Formula);
		Return Undefined;
	EndTry;
	Return Норма;
EndFunction

#EndRegion

#Region Queue

Procedure Enqueue(Package, Number, S)
	Name = Format(CurrentDate(), "DF=yyyyMMdd_HHmmss") + "_" + Format(Number, "ND=4; NLZ=; NG=0") + "_"
		+ Package.package_id + ".json";
	WriteText(S.QueueDir + Name, ToJSON(Package));
	WriteLog(S, "queued " + Name);
EndProcedure

// Надсилає файли черги від найстарішого. Перша мережева помилка зупиняє обхід (повтор — наступний запуск).
Function SendQueue(S)
	Files = FindFiles(S.QueueDir, "*.json");
	Names = New ValueList;
	For Each F In Files Do
		Names.Add(F.FullName);
	EndDo;
	Names.SortByValue();
	For Each Item In Names Do
		Path = Item.Value;
		Code = Send(ReadText(Path), S);
		If Code = 200 Or Code = 201 Then
			MoveFile(Path, S.SentDir + FileName(Path));
			WriteLog(S, "sent " + FileName(Path) + " -> " + Format(Code, "NG=0"));
		ElsIf Code = 400 Then
			MoveFile(Path, S.ErrorDir + FileName(Path));
			WriteLog(S, "rejected " + FileName(Path) + ": see the exchange log of the program");
		Else
			WriteLog(S, "retry later " + FileName(Path) + " (code " + Format(Code, "NG=0") + ", dir " + S.QueueDir + ")");
			Return False;
		EndIf;
	EndDo;
	Return True;
EndFunction

// HTTP-код відповіді; 0 — немає зв'язку.
Function Send(Body, S)
	Try
		Connection = New HTTPConnection(S.Host, S.Port, , , S.Proxy, S.Timeout, New OpenSSLSecureConnection);
		Headers = New Map;
		Headers.Insert("Content-Type", "application/json; charset=utf-8");
		Headers.Insert("Authorization", "Bearer " + Token(S));
		Request = New HTTPRequest(S.Resource, Headers);
		Request.SetBodyFromString(Body, TextEncoding.UTF8, ИспользованиеByteOrderMark.НеИспользовать);
		Response = Connection.Post(Request);
		If Response.StatusCode >= 400 Then
			WriteLog(S, "HTTP " + Response.StatusCode + ": " + Left(Response.GetBodyAsString(), 500));
		EndIf;
		Return Response.StatusCode;
	Except
		WriteLog(S, "no connection: " + ErrorDescription());
		Return 0;
	EndTry;
EndFunction

#EndRegion

#Region Files

// Власний запис JSON: конфігурація 1С підприємства працює в режимі сумісності, де JSONWriter, StrFind і StrSplit недоступні.
Function ToJSON(V)
	T = TypeOf(V);
	If V = Undefined Or V = Null Then
		Return "null";
	ElsIf T = Type("Number") Then
		Return Format(V, "NDS=.; NG=0; NZ=0");
	ElsIf T = Type("Boolean") Then
		Return ?(V, "true", "false");
	ElsIf T = Type("Array") Then
		R = "";
		For Each E In V Do
			R = R + ?(R = "", "", ",") + ToJSON(E);
		EndDo;
		Return "[" + R + "]";
	ElsIf T = Type("Structure") Then
		R = "";
		For Each KV In V Do
			R = R + ?(R = "", "", ",") + """" + KV.Key + """:" + ToJSON(KV.Value);
		EndDo;
		Return "{" + R + "}";
	EndIf;
	R = StrReplace(String(V), "\", "\\");
	R = StrReplace(R, """", "\""");
	R = StrReplace(R, Chars.CR, "");
	R = StrReplace(R, Chars.LF, "\n");
	R = StrReplace(R, Chars.Tab, " ");
	Return """" + R + """";
EndFunction

Procedure EnsureDirs(S)
	CreateDirectory(S.QueueDir);
	CreateDirectory(S.SentDir);
	CreateDirectory(S.ErrorDir);
EndProcedure

Function ReadState(S)
	F = New File(S.StateFile);
	If Not F.Exist() Then
		Return Date(1, 1, 1);
	EndIf;
	Text = TrimAll(ReadText(S.StateFile));
	Return ?(Text = "", Date(1, 1, 1), XMLValue(Type("Date"), Text));
EndFunction

Procedure WriteState(S, Value)
	WriteText(S.StateFile, XMLString(Value));
EndProcedure

Function ReadText(Path)
	Doc = New TextDocument;
	Doc.Read(Path, TextEncoding.UTF8);
	Return Doc.GetText();
EndFunction

Procedure WriteText(Path, Text)
	Writer = New TextWriter(Path, TextEncoding.UTF8, , False);
	Writer.Write(Text);
	Writer.Close();
EndProcedure

Function Token(S)
	TF = New File(S.TokenFile);
	If Not IsBlankString(S.Token) Or Not TF.Exist() Then
		Return TrimAll(S.Token);
	EndIf;
	Return TrimAll(ReadText(S.TokenFile));
EndFunction

Function FileName(Path)
	F = New File(Path);
	Return F.Name;
EndFunction

// Журнал: файл у робочій папці і журнал реєстрації 1С (подія «CakeTech») — його видно з 1С без доступу до сервера.
Procedure WriteLog(S, Message)
	WriteLogEvent("CakeTech", ?(Find(Message, "ERROR") = 1 Or Find(Message, "no connection") = 1 Or Find(Message, "HTTP ") = 1
		Or Find(Message, "retry") = 1, EventLogLevel.Error, EventLogLevel.Information), , , Message);
	Writer = New TextWriter(S.LogFile, TextEncoding.UTF8, , True);
	Writer.WriteLine(Format(CurrentDate(), "DF='yyyy-MM-dd HH:mm:ss'") + "  " + Message);
	Writer.Close();
EndProcedure

#EndRegion

#Region Launch

// Регламентне завдання (загальний модуль): працює лише в базах зі списку JobBases.
Procedure CakeTechExchangeJob() Export
	S = Settings();
	If Find("," + StrReplace(S.JobBases, " ", "") + ",", "," + BaseName(S) + ",") = 0 Then
		Return;
	EndIf;
	RunExchange();
EndProcedure

#EndRegion

// >>> EPF: лише для зовнішньої обробки; у загальному модулі цього блоку немає.
// Звичайний застосунок: тіло модуля виконується, коли файл обробки відкривають у 1С:Підприємстві
// («Файл → Відкрити»), тож форма не потрібна.
If RunExchange() Then
	Message("CakeTech: OK");
Else
	Message("CakeTech: see the log file");
EndIf;
