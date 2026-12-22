// Adobe Stock Direct Vector JSON -> Illustrator 10 EPS Builder
// Created by Alip Saefulloh (https://github.com/alipsaefulloh/TracePilot)

#target illustrator
app.userInteractionLevel = UserInteractionLevel.DONTDISPLAYALERTS;

// === TRACE CONFIGURATION (Auto-synced by TracePilot) ===
var TRACE_MODE = "COLOR";
var ARTBOARD_SIZE = 2000;

var scriptFile = new File($.fileName);
var baseFolder = scriptFile.parent;
var epsFolder = new Folder(baseFolder.fsName + "/02_clean_eps");
var doneFlag = new File(baseFolder.fsName + "/.trace_done");
var errFlag = new File(baseFolder.fsName + "/.trace_error");

function getBaseName(fileName) {
    var dotIdx = fileName.lastIndexOf(".");
    return dotIdx > 0 ? fileName.substring(0, dotIdx) : fileName;
}

function buildPathItem(container, pts, fillColor, isHole) {
    var pathItem = container.pathItems.add();

    for (var i = 0; i < pts.length; i++) {
        var ptData = pts[i];
        var pp = pathItem.pathPoints.add();
        pp.anchor = ptData.a;
        pp.leftDirection = ptData.l;
        pp.rightDirection = ptData.r;
        // CORNER preserves exact Bezier handles from vtracer on both smooth curves and sharp cusps
        pp.pointType = PointType.CORNER;
    }

    pathItem.closed = true;
    pathItem.stroked = false;
    if (fillColor) {
        pathItem.filled = true;
        pathItem.fillColor = fillColor;
    }
    // Non-zero winding rule (required for Illustrator 10 EPS compatibility)
    try { pathItem.evenodd = false; } catch (eoErr) {}
    if (isHole !== null && typeof isHole !== "undefined") {
        try {
            pathItem.polarity = isHole ? PolarityValues.NEGATIVE : PolarityValues.POSITIVE;
        } catch (polErr) {}
    }

    return pathItem;
}

function unwrapSubpath(entry) {
    if (entry && entry.points && entry.points.length) {
        return { points: entry.points, hole: !!entry.hole };
    }
    return { points: entry, hole: null };
}

function convertJsonToEps(jsonFile, outEpsFile) {
    jsonFile.open("r");
    var rawText = jsonFile.read();
    jsonFile.close();

    var data = eval("(" + rawText + ")");
    var abSize = data.artboard || ARTBOARD_SIZE;

    var doc = app.documents.add(DocumentColorSpace.RGB, abSize, abSize);
    try {
        doc.rulerOrigin = [0, 0];
        var masterGroup = doc.groupItems.add();

        for (var i = 0; i < data.layers.length; i++) {
            var layer = data.layers[i];
            var rgb = new RGBColor();
            rgb.red = layer.rgb[0];
            rgb.green = layer.rgb[1];
            rgb.blue = layer.rgb[2];

            var subpaths = layer.subpaths;
            if (!subpaths || subpaths.length === 0) continue;

            if (subpaths.length === 1) {
                var single = unwrapSubpath(subpaths[0]);
                buildPathItem(masterGroup, single.points, rgb, false);
            } else {
                var comp = masterGroup.compoundPathItems.add();
                for (var s = 0; s < subpaths.length; s++) {
                    var sub = unwrapSubpath(subpaths[s]);
                    if (!sub.points || sub.points.length < 3) continue;
                    buildPathItem(comp, sub.points, rgb, sub.hole);
                }
            }
        }

        var epsOpts = new EPSSaveOptions();
        epsOpts.compatibility = Compatibility.ILLUSTRATOR10;
        epsOpts.preview = EPSPreview.COLORTIFF;
        epsOpts.embedAllFonts = false;
        epsOpts.embedLinkedFiles = false;
        epsOpts.includeDocumentThumbnails = true;
        epsOpts.cmykPostScript = false;
        epsOpts.postScript = EPSPostScriptLevelEnum.LEVEL2;

        doc.saveAs(outEpsFile, epsOpts);
    } finally {
        doc.close(SaveOptions.DONOTSAVECHANGES);
    }
}

function main() {
    if (errFlag.exists) {
        errFlag.remove();
    }
    if (!epsFolder.exists) {
        epsFolder.create();
    }

    var svgOld = epsFolder.getFiles("*.svg");
    for (var s = 0; s < svgOld.length; s++) {
        try { svgOld[s].remove(); } catch (e) {}
    }

    var jsonFiles = epsFolder.getFiles("*.json");
    for (var i = 0; i < jsonFiles.length; i++) {
        var f = jsonFiles[i];
        if (!(f instanceof File)) continue;

        var baseName = getBaseName(f.name);
        var outEps = new File(epsFolder.fsName + "/" + baseName + ".eps");

        convertJsonToEps(f, outEps);
        try { f.remove(); } catch (rmErr) {}
    }
}

try {
    main();
} catch (err) {
    errFlag.open("w");
    errFlag.write("Line " + err.line + ": " + err.message);
    errFlag.close();
} finally {
    doneFlag.open("w");
    doneFlag.write("done");
    doneFlag.close();
    app.quit();
}
