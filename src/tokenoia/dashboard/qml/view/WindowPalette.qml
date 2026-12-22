// The window's colours: palette.js's for the chosen theme and, in the Transparent theme from 70 % transparency up, a
// shadow colour that raises the texts, so they stay readable over whatever shows through. The widget's FullView does
// the same on its own background, which the window always is. Dashboard.qml binds the bridge's theme and transparency
// and whether the System theme is dark. Pure QtQml, so the QML tests check the rule the window uses.
import QtQml
import "../shared/palette.js" as Palette

QtObject {
    // "system", "light", "dark" or "transparent", and the transparency in percent, as the bridge gives them.
    property string theme: "system"
    property bool systemIsDark: false
    property int transparency: 40
    readonly property string shadowColor: "#99000000"
    readonly property bool shadowed: theme === "transparent" && transparency >= 70
    readonly property var pal: {
        const p = Palette.resolve(theme, systemIsDark, transparency)
        if (shadowed)
            p.shadow = shadowColor
        return p
    }
}
