"""The tables every Epi Info 7 project has, as they are in the SQLite sample that CDC publishes with its source, and the names
Epi Info keeps for itself. Epi Info is licensed under Apache 2.0."""

TABLES = [
    'CREATE TABLE [metaBackgrounds] ([BackgroundId] INTEGER PRIMARY KEY NOT null, [ImageId] integer null, [ImageLayout] text(10) null, [Color] integer null)',
    'CREATE TABLE [metaDataTypes] ([DataTypeId] integer NOT null primary key, [HasPattern] yesno NOT null, [HasSize] yesno NOT null, [HasRange] yesno NOT null, [Name] text(30) NOT null)',
    'CREATE TABLE [metaDbInfo] ([ProjectId] TEXT NOT null, [ProjectLocation] text(255) NOT null, [ProjectName] text(64) NOT null, [EpiVersion] text(20) NOT null, [Purpose] integer NOT null)',
    'CREATE TABLE [metaFieldTypes] ([FieldTypeId] integer NOT null primary key, [Name] text(50) NOT null, [HasFont] yesno NOT null, [HasRepeatLast] yesno NOT null, [HasRequired] yesno NOT null, [HasReadOnly] yesno NOT null, [HasRetainImageSize] yesno NOT null, [IsDropDown] yesno NOT null, [IsGridColumn] yesno NOT null, [IsSystem] yesno NOT null, [DefaultPatternId] integer NOT null, [DataTypeId] integer NOT null)',
    'CREATE TABLE [metaImages] ([ImageId] INTEGER PRIMARY KEY NOT null, [Image] LONGBINARY null, [ImageUniqueValue] integer null)',
    'CREATE TABLE [metaLayerRenderTypes] ([LayerRenderTypeId] integer NOT null primary key, [Name] text(30) NOT null)',
    'CREATE TABLE [metaLayers] ([LayerId] INTEGER PRIMARY KEY NOT null, [Gml] TEXT null, [GmlSchema] TEXT null, [Name] text(64) NOT null, [Description] text(255) null, [FileName] text null)',
    'CREATE TABLE [metaMaps] ([MapId] INTEGER PRIMARY KEY NOT null, [Name] text(64) NOT null, [Title] text(255) null)',
    'CREATE TABLE [metaPatterns] ([PatternId] integer NOT null primary key, [Expression] text(30) NOT null, [Mask] text(30) NOT null, [FormattedExpression] text(30) NOT null, [DataTypeId] integer NOT null)',
    'CREATE TABLE [metaPrograms] ([ProgramId] INTEGER PRIMARY KEY NOT null, [Name] text(64) NOT null, [Content] TEXT NOT null, [Comment] TEXT null, [DateCreated] TEXT NOT null, [DateModified] TEXT NOT null, [Author] text(64) null)',
    'CREATE TABLE [metaViews] ([ViewId] INTEGER PRIMARY KEY NOT null, [Name] text(64) NOT null, [IsRelatedView] yesno NOT null, [CheckCode] TEXT null, [CheckCodeBefore] TEXT null, [CheckCodeAfter] TEXT null, [RecordCheckCodeBefore] TEXT null, [RecordCheckCodeAfter] TEXT null, [CheckCodeVariableDefinitions] TEXT null, [Width] integer null, [Height] integer null, [Orientation] text(16) NOT null, [LabelAlign] text(16) NOT null, [EIWSOrganizationKey] text(64) null, [EIWSFormId] text(64) null, [EWEOrganizationKey] text(64) null, [EWEFormId] text(64) null)',
    'CREATE TABLE [metaMapLayers] ([MapLayerId] INTEGER PRIMARY KEY NOT null, [RenderField] text(64) null, [MarkerColor] integer null, [RampBeginColor] integer null, [RampEndColor] integer null, [ClassBreaks] integer null, [DataTableName] text(64) null, [DataTableKey] text(64) null, [FeatureKey] text(64) null, [LineColor] integer null, [FillColor] integer null, [PolygonOutlineColor] integer null, [MapId] integer NOT null, [LayerId] integer NOT null, [LayerRenderTypeId] integer NOT null)',
    'CREATE TABLE [metaMapPoints] ([MapPointId] INTEGER PRIMARY KEY NOT null, [DataSourceTableName] text(64) NOT null, [DataSourceXCoordinateColumnName] text(64) NOT null, [DataSourceYCoordinateColumnName] text(64) NOT null, [DataSourceLabelColumnName] text(64) null, [Size] integer NOT null, [Color] integer NOT null, [MapId] integer NOT null)',
    'CREATE TABLE [metaPages] ([PageId] INTEGER PRIMARY KEY NOT null, [Name] text(64) NOT null, [Position] INTEGER NOT null, [CheckCodeBefore] TEXT null, [CheckCodeAfter] TEXT null, [BackgroundId] integer NOT null, [ViewId] integer NOT null)',
    'CREATE TABLE [metaFields] ([FieldId] INTEGER PRIMARY KEY NOT null, [UniqueId] TEXT null, [Name] text(64) NOT null, [PromptText] TEXT null, [ControlFontFamily] text(127) null, [ControlFontStyle] text(50) null, [ControlFontSize] double null, [ControlTopPositionPercentage] double null, [ControlLeftPositionPercentage] double null, [ControlHeightPercentage] double null, [ControlWidthPercentage] double null, [TabIndex] double null, [HasTabStop] yesno null, [PromptFontFamily] text(127) null, [PromptFontStyle] text(50) null, [PromptFontSize] double null, [PromptScriptName] text(20) null, [PromptTopPositionPercentage] double null, [PromptLeftPositionPercentage] double null, [ControlScriptName] text(20) null, [ShouldRepeatLast] yesno null, [IsRequired] yesno null, [IsReadOnly] yesno null, [IsEncrypted] yesno null, [ShouldRetainImageSize] yesno null, [MaxLength] INTEGER null, [Lower] text(20) null, [Upper] text(20) null, [Pattern] text(50) null, [ShowTextOnRight] yesno null, [CheckCodeBefore] TEXT null, [CheckCodeAfter] TEXT null, [RelateCondition] TEXT null, [ShouldReturnToParent] yesno null, [SourceTableName] text(255) null, [CodeColumnName] text(255) null, [TextColumnName] text(255) null, [Sort] yesno null, [IsExclusiveTable] yesno null, [DataTableName] text(64) null, [SourceFieldId] integer null, [FieldTypeId] integer NOT null, [RelatedViewId] integer null, [List] TEXT null, [BackgroundColor] integer null, [ViewId] integer NOT null, [PageId] integer null)',
    'CREATE TABLE [metaGridColumns] ([GridColumnId] INTEGER PRIMARY KEY NOT null, [Name] text(64) NOT null, [Size] INTEGER null, [Position] INTEGER NOT null, [Text] text(64) NOT null, [ShouldRepeatLast] yesno NOT null, [IsRequired] yesno null, [IsReadOnly] yesno null, [Pattern] text(64) null, [Upper] text(20) null, [Lower] text(20) null, [Width] integer NOT null, [SourceTableName] text(50) null, [CodeColumnName] text(50) null, [TextColumnName] text(50) null, [Sort] yesno null, [IsExclusiveTable] yesno null, [DataTableName] text(64) null, [FieldId] integer NOT null, [FieldTypeId] integer NOT null, [IsUniqueField] yesno null)',
    'CREATE TABLE [metaLinks] ([LinkId] INTEGER PRIMARY KEY NOT null, [FromRecordGuid] text(255) NOT null, [ToRecordGuid] text(255) NOT null, [FromViewId] integer NOT null, [ToViewId] integer NOT null)',
]
ROWS = {
    "metaFieldTypes": [
        (1, 'Text', 1, 1, 1, 1, 0, 1, 1, 0, 0, 2), (2, 'Label/Title', 0, 0, 0, 0, 0, 0, 0, 0, 0, 9), (3, 'Text (Uppercase)', 1, 1, 1, 1, 0, 0, 0, 0, 0, 2), (4, 'Multiline', 1, 1, 1, 1, 0, 0, 0, 0, 0, 2),
        (5, 'Number', 1, 1, 1, 1, 0, 0, 1, 0, 2, 1), (6, 'Phone Number', 1, 1, 1, 1, 0, 0, 1, 0, 7, 7), (7, 'Date', 1, 1, 1, 1, 0, 0, 1, 0, 9, 3), (8, 'Time', 1, 1, 1, 1, 0, 0, 1, 0, 14, 4),
        (9, 'Date/Time', 1, 1, 1, 1, 0, 0, 1, 0, 16, 5), (10, 'Checkbox', 0, 1, 0, 1, 0, 0, 1, 0, 0, 6), (11, 'Yes/No', 1, 1, 1, 1, 0, 0, 1, 0, 0, 8), (12, 'Option', 0, 0, 0, 0, 0, 0, 0, 0, 0, 2),
        (13, 'Command Button', 1, 0, 0, 0, 0, 0, 0, 0, 0, 9), (14, 'Image', 0, 0, 0, 0, 1, 0, 0, 0, 0, 0), (15, 'Mirror', 1, 0, 0, 0, 0, 0, 0, 0, 0, 9), (16, 'Grid', 0, 0, 0, 0, 0, 0, 0, 0, 0, 9),
        (17, 'Legal Values', 1, 1, 1, 1, 0, 1, 1, 0, 0, 9), (18, 'Codes', 1, 1, 1, 1, 0, 1, 0, 0, 0, 9), (19, 'Comment Legal', 1, 1, 1, 1, 0, 1, 1, 0, 0, 9), (20, 'Relate', 1, 0, 0, 0, 0, 0, 0, 0, 0, 9),
        (21, 'Group', 0, 0, 0, 0, 0, 0, 0, 0, 0, 9), (22, 'RecStatus', 0, 0, 0, 0, 0, 0, 0, 1, 0, 1), (23, 'UniqueKey', 0, 0, 0, 0, 0, 0, 0, 1, 0, 1), (24, 'ForeignKey', 0, 0, 0, 0, 0, 0, 0, 1, 0, 1),
        (25, 'GUID', 0, 0, 0, 0, 0, 0, 0, 0, 0, 10), (26, 'GlobalRecordId', 0, 0, 0, 0, 0, 0, 0, 0, 0, 2), (27, 'List', 1, 1, 1, 1, 0, 1, 0, 0, 0, 9), (99, 'Unknown', 0, 0, 0, 0, 0, 0, 0, 0, 0, 9),
    ],
    "metaDataTypes": [
        (0, 0, 0, 0, 'Object'), (1, 1, 0, 1, 'Number'), (2, 0, 1, 0, 'Text'), (3, 0, 0, 1, 'Date'),
        (4, 0, 0, 0, 'Time'), (5, 0, 0, 0, 'DateTime'), (6, 0, 0, 0, 'Boolean'), (7, 1, 0, 0, 'PhoneNumber'),
        (8, 0, 0, 0, 'YesNo'), (9, 0, 0, 0, 'Unknown'), (10, 0, 0, 0, 'GUID'),
    ],
    "metaPatterns": [
        (1, 'None', '', '', 1), (2, '#', '#', '#', 1), (3, '##', '##', '##', 1), (4, '###', '###', '###', 1),
        (5, '####', '####', '####', 1), (6, '##.##', '##.##', '##.##', 1), (7, '##.###', '##.###', '##.###', 1), (8, 'MM-DD-YYYY', '##-##-####', 'MM-dd-yyyy', 3),
        (9, 'DD-MM-YYYY', '##-##-####', 'dd-MM-yyyy', 3), (10, 'YYYY-MM-DD', '####-##-##', 'yyyy-MM-dd', 3), (11, 'HH:MM AMPM', '##:## ??', 'hh:mm tt', 4), (12, 'HH:MM', '##:##', 'HH:mm', 4),
        (13, 'HH:MM:SS AMPM', '##:##:## ??', 'hh:mm:ss tt', 4), (14, 'HH:MM:SS', '##:##:##', 'HH:mm:ss', 4), (15, 'MM-DD-YYYY HH:MM AMPM', '##-##-#### ##:## ??', 'MM-dd-yyyy hh:mm tt', 5), (16, 'DD-MM-YYYY HH:MM AMPM', '##-##-#### ##:## ??', 'dd-MM-yyyy hh:mm tt', 5),
        (17, 'YYYY-MM-DD HH:MM AMPM', '####-##-## ##:## ??', 'yyyy-MM-dd hh:mm tt', 5), (18, 'MM-DD-YYYY HH:MM', '##-##-#### ##:##', 'MM-dd-yyyy HH:mm', 5), (19, 'DD-MM-YYYY HH:MM', '##-##-#### ##:##', 'dd-MM-yyyy HH:mm', 5), (20, 'YYYY-MM-DD HH:MM', '####-##-## ##:##', 'yyyy-MM-dd HH:mm', 5),
        (21, 'MM-DD-YYYY HH:MM:SS AMPM', '##-##-#### ##:##:## ??', 'MM-dd-yyyy hh:mm:ss tt', 5), (22, 'DD-MM-YYYY HH:MM:SS AMPM', '##-##-#### ##:##:## ??', 'dd-MM-yyyy hh:mm:ss tt', 5), (23, 'YYYY-MM-DD HH:MM:SS AMPM', '####-##-## ##:##:## ??', 'yyyy-MM-dd hh:mm:ss tt', 5), (24, 'MM-DD-YYYY HH:MM:SS', '##-##-#### ##:##:##', 'MM-dd-yyyy HH:mm:ss', 5),
        (25, 'DD-MM-YYYY HH:MM:SS', '##-##-#### ##:##:##', 'dd-MM-yyyy HH:mm:ss', 5), (26, 'YYYY-MM-DD HH:MM:SS', '####-##-## ##:##:##', 'yyyy-MM-dd HH:mm:ss', 5), (27, 'None', 'CCCCCCCCCCCCCCCCCCCC', 'CCCCCCCCCCCCCCCCCCCC', 7), (28, 'Numeric', '####################', '####################', 7),
        (29, '###-####', '###-####', '###-####', 7), (30, '###-###-####', '###-###-####', '###-###-####', 7), (31, '###-###-###-####', '###-###-###-####', '###-###-###-####', 7), (32, '#-###-###-###-####', '#-###-###-###-####', '#-###-###-###-####', 7),
    ],
    "metaLayerRenderTypes": [
        (1, 'Simple'), (2, 'Choropleth'), (3, 'Dot Density'), (4, 'Unique Values'),
    ],
}
RESERVED = frozenset("""
ABSOLUTE ABSTRACT ACTION ADA ADD ALERT ALL ALLOCATE ALPHANUMERIC ALTER ALWAYS ANCHOR AND ANY APPEND ARE AREA ARGUMENTS ARRAY AS ASC ASCENDING ASSERTION ASSIGN AT AUTHORIZATION
AUTOINCREMENT AUTOSEARCH AVG BEEP BEGIN BETWEEN BINARY BIT BITMAP BIT_LENGTH BLUR BOOLEAN BOTH BREAK BUTTON BY BYTE CALLEE CALLER CANCEL CAPTUREEVENTS CASCADE CASCADED CASE CATALOG
CATCH CHAR CHARACTER CHARACTER_LENGTH CHAR_LENGTH CHECK CHECKBOX CLASS CLEAR CLEARINTERVAL CLEARTIMEOUT CLIPBOARD CLOSE CLOSED CLOSEOUT CMD COALESCE CODE        COLLATE COLLATION
COLUMN COLUMNSIZE COMBINE COMMANDLINE COMMENT COMMIT COMPRESS CONFIRM CONNECT CONNECTION CONST CONSTRAINT CONSTRAINTS CONSTRUCTOR CONTAINS CONTINUE CONVERT CORRESPONDING COUNT
COUNTER COXPH CREATE CROSS CURRENCY CURRENT CURRENT_DATE CURRENT_TIME CURRENT_TIMESTAMP CURRENT_USER CURSOR DATABASE DATABASES DATE DATEFORMAT DATETIME DAY DBVALUES DBVARIABLES
DBVIEWS DEALLOCATE DEBUGGER DEC DECIMAL DECLARE DECOMPRESS DEFAULT DEFAULTSTATUS DEFERRABLE DEFERRED DEFINE DELETE DELETED DENOMINATOR DESC DESCENDING DESCRIBE DESCRIPTOR DIALOG
DISALLOW DISCONNECT DISPLAY DISTINCT DISTINCTROW DLLOBJECT DO DOCUMENT DOMAIN DOUBLE DROP ELEMENT ELSE ELSEIF END END-EXEC ENDBEFORE ENUM EQV ESCAPE EVAL EXCEPT EXCEPTION EXEC
EXECUTE EXISTS EXIT EXPORT EXTENDS EXTERNAL EXTRACT FALSE FETCH FIELDVAR FILESPEC FILEUPLOAD FINAL FINALLY FIND FIRST FIRSTSAVELOGONNAME FIRSTSAVETIME FKEY FLOAT FLOAT4 FLOAT8
FOCUS FOR FOREIGN FORM FORTRAN FOUND FRAME FRAMES FREQ FREQGRAPH FROM FULL FUNCTION GENERAL GET GETCLASS GLOBAL GLOBALID    GLOBALRECORDID GO GOTO GOTOFORM GRANT GRAPH GRAPHTYPE
GRIDLINES GRIDTABLE GROUP GROUPVAR GUID HAVING HEADER HELP HIDDEN HIDE HISTORY HIVALUE HOME HOUR HYPERLINKS IDENTITY IEEEDOUBLE IEEESINGLE IF IGNORE IMAGE IMMEDIATE IMP IMPLEMENTS
IMPORT IN INCLUDE INDEX INDICATOR INFINITY INITIALLY INNER INNERHEIGHT INNERWIDTH INPUT INSENSITIVE INSERT INSTANCEOF INT INTEGER INTEGER1 INTEGER2 INTEGER4 INTERFACE INTERSECT
INTERVAL INTO IS ISFINITE ISNAN ISOLATION JAVA JAVAARRAY JAVACLASS JAVAOBJECT JAVAPACKAGE JOIN KEY KEYVARS KMSURVIVAL LABEL LANGUAGE LAST LASTSAVELOGONNAME LASTSAVETIME LEADING
LEFT LENGTH LET LEVEL LIKE LINENUMBERS LINK LINKNAME LIST LOCAL LOCATION LOCATIONBAR LOGICAL LOGICAL1 LOGISTIC LONG LONGBINARY LONGTEXT LOVALUE LOWER MAP MATCH MATCHING MATCHVAR
MATH MAX MEANS MEMO MENUBAR MERGE MIMETYPE MIN MINUTE MISSING MOD MODDATE    MODULE MODUSER    MONEY MONTH MOVEBY MOVETO MULTIGRAPH NAME NAMES NAN NATIVE NATURAL NAVIGATE NAVIGATOR
NCHAR NETSCAPE NEW NEWPAGE NEWRECORD NEXT NO NOIMAGE NOINTERCEPT NONE NOT NOWRAP NULL NULLIF NUMBER NUMERIC OBJECT OCTET_LENGTH OF OFF OLEOBJECT ON ONBLUR ONERROR ONFOCUS ONLOAD
ONLY ONUNLOAD OPEN OPENER OPTION OR ORDER OUTER OUTERHEIGHT OUTERWIDTH OUTPUT OUTTABLE OVERLAPS OVERLAYNEXT OWNERACCESS PACKAGE PACKAGES PAD PAGEXOFFSET PAGEYOFFSET PARAMETERS
PARENT PARSEFLOAT PARSEINT PARTIAL PASCAL PASSWORD PERCENT PERCENTS PERMANENT PERSONALBAR PGMNAME PIVOT PLUGIN POSITION PRECISION PREPARE PRESERVE PRIMARY PRINT PRINTOUT PRIOR
PRIVATE PRIVILEGES PROC PROCEDURE PROCESS PROMPT PROTECTED PROTOTYPE PSUVAR PUBLIC PVALUE QUIT RADIO READ REAL RECDELETED RECODE RECORDCOUNT RECSTATUS REF REFERENCES REGEXP REGRESS
RELATE RELATIVE RELEASEEVENTS REPEAT REPLACE REPORT REPORTDATA RESET RESIZEBY RESIZETO RESPONSEVAR RESTRICT RETURN REVOKE RIGHT ROLLBACK ROUTEEVENT ROUTEOUT ROWS RUNPGM RUNSILENT
SCHEMA SCROLL SCROLLBARS SCROLLBY SCROLLTO SECOND SECTION SELECT SELF SESSION SESSION_USER SET SETINTERVAL SETTIMEOUT SHORT SHOWOBSERVED SHOWPROMPTS SHOWSINGLECASES SINGLE SIZE
SMALLINT SOME SORT SPACE SQL SQLCA SQLCODE SQLERROR SQLNULL SQLREAL SQLSTATE SQLSTRING SQLWARNING STARTFROM STATIC STATISTICS STATUS STATUSBAR STDEV STDEVP STOP STRATAVAR STRING
SUBMIT SUBSTRING SUM SUMOF SUN SUPER SWITCH SYNCHRONIZED SYSALTITUDE SYSBARCODE SYSLATITUDE SYSLONGITUDE SYSTEMDATE SYSTEMTIME SYSTEM_USER TABLE TABLEID TABLES TAINT TEMPLATE
TEMPORARY TEXT TEXTAREA TEXTFONT TEXTINPUT THEN THIS THREED THROW THROWS TIME TIMESTAMP TIMEUNIT TIMEVAR TIMEZONE_HOUR TIMEZONE_MINUTE TITLETEXT TO TOOLBAR TOP TOSTRING TRAILING
TRANSACTION TRANSFORM TRANSIENT TRANSLATE TREE TRIM TRUE TRY TYPEOF TYPEOUT UNDEFINE UNDELETE UNESCAPE UNHIDE UNION UNIQUE UNIQUEKEY UNIQUEROWID UNKNOWN UNTAINT UNWATCH UPDATE
UPPER USAGE USEBROWSER USER USING VALUE VALUEOF VALUES VALUEVAR VAR VARBINARY VARCHAR VARP VARYING VIEW VIEWNAME VOID WATCH WEIGHTVAR WHEN WHENEVER WHERE WHILE WINDOW WITH WORK
WRITE XOR YEAR YESNO YN ZONE
""".split())
