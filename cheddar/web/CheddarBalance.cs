// Lets Cheddar test how hard a level is: it plays the level many times and counts what happens.
// Put this file anywhere in the Assets folder of your project. There is nothing to add to a scene.
// It does nothing unless the built game is started with -cheddarBalance.
//
// Cheddar can't play your game by itself, so the game has to say how to play it. In a script of your level:
//     CheddarBalance.Player = player.transform;          // and Goal, if the player has a NavMeshAgent: the simple bot walks there
//     CheddarBalance.Goal = exit.transform;
//     CheddarBalance.Actions = new System.Action[] { Jump, Attack };   // the simple bot presses them at random
//     CheddarBalance.Bot = () => { ... };                // or your own way to play, called every frame instead of the simple bot
// And where a run ends:
//     CheddarBalance.Win();
//     CheddarBalance.Lose("spikes");
//     CheddarBalance.Value("health", health);            // any number you want in the report
//
// Works in Unity 2021 and newer, with the built-in AI module (NavMeshAgent).

using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEngine;
using UnityEngine.AI;
using UnityEngine.SceneManagement;

public sealed class CheddarBalance : MonoBehaviour
{
    public static Action Bot;
    public static Transform Player;
    public static Transform Goal;
    public static Action[] Actions;
    public static float LongestRun = 120f;      // seconds of the game, after which a run counts as not won
    public static float Speed = 5f;             // how much faster than normal the game runs

    public static bool On { get; private set; }

    static readonly Dictionary<string, float> values = new Dictionary<string, float>();
    static string outcome;
    static string why = "";

    static int runs = 30;
    static string test = "";
    static string level = "";

    public static void Win() { End("win", ""); }

    public static void Lose(string reason = "") { End("lose", reason); }

    public static void Value(string name, float x)
    {
        if (On && name != null && !float.IsNaN(x) && !float.IsInfinity(x)) values[name] = x;
    }

    static void End(string how, string reason)
    {
        if (!On || outcome != null) return;
        outcome = how;
        why = reason ?? "";
    }

    static string Argument(string[] args, string name)
    {
        int at = Array.IndexOf(args, name);
        return at >= 0 && at + 1 < args.Length ? args[at + 1] : "";
    }

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Begin()
    {
        string[] args = Environment.GetCommandLineArgs();
        if (Array.IndexOf(args, "-cheddarBalance") < 0) return;
        On = true;
        int asked;
        if (int.TryParse(Argument(args, "-runs"), out asked)) runs = Mathf.Clamp(asked, 1, 500);
        test = Argument(args, "-cheddarTest");
        level = Argument(args, "-cheddarLevel");
        var holder = new GameObject("CheddarBalance");
        holder.hideFlags = HideFlags.HideInHierarchy;
        DontDestroyOnLoad(holder);
        holder.AddComponent<CheddarBalance>();
    }

    IEnumerator Start()
    {
        QualitySettings.vSyncCount = 0;
        if (level.Length == 0) level = SceneManager.GetActiveScene().name;
        if (!Application.CanStreamedLevelBeLoaded(level))
        {
            Debug.LogError("CheddarBalance: there is no scene called " + level + " in the build.");
            Application.Quit();
            yield break;
        }
        int first = Environment.TickCount & 0xffffff;
        for (int run = 1; run <= runs; run++)
        {
            int seed = first + run;
            UnityEngine.Random.InitState(seed);
            outcome = null;
            why = "";
            values.Clear();
            yield return SceneManager.LoadSceneAsync(level);
            yield return null;
            float began = Time.time, nextWalk = 0f, nextPress = 0f;
            while (outcome == null && Time.time - began < LongestRun)
            {
                Time.timeScale = Speed;
                try
                {
                    if (Bot != null) Bot();
                    else Simple(ref nextWalk, ref nextPress);
                }
                catch (Exception error) { Debug.LogException(error); }
                yield return null;
            }
            Write(run, seed, outcome ?? "timeout", Time.time - began);
        }
        Application.Quit();
    }

    static void Simple(ref float nextWalk, ref float nextPress)
    {
        if (Player != null && Goal != null && Time.time >= nextWalk)
        {
            nextWalk = Time.time + 0.5f;
            var agent = Player.GetComponent<NavMeshAgent>();
            if (agent != null && agent.isOnNavMesh) agent.SetDestination(Goal.position);
        }
        if (Actions != null && Actions.Length > 0 && Time.time >= nextPress)
        {
            nextPress = Time.time + UnityEngine.Random.Range(0.1f, 0.6f);
            Actions[UnityEngine.Random.Range(0, Actions.Length)]?.Invoke();
        }
    }

    static void Write(int run, int seed, string how, float seconds)
    {
        var line = new StringBuilder("{");
        line.Append("\"test\":").Append(Quoted(test)).Append(",\"run\":").Append(run).Append(",\"seed\":").Append(seed);
        line.Append(",\"result\":").Append(Quoted(how)).Append(",\"why\":").Append(Quoted(why)).Append(",\"seconds\":").Append(Number(seconds));
        if (Player != null)
        {
            Vector3 p = Player.position;
            line.Append(",\"at\":[").Append(Number(p.x)).Append(',').Append(Number(p.y)).Append(',').Append(Number(p.z)).Append(']');
        }
        line.Append(",\"values\":{");
        string comma = "";
        foreach (var value in values)
        {
            line.Append(comma).Append(Quoted(value.Key)).Append(':').Append(Number(value.Value));
            comma = ",";
        }
        line.Append("}}\n");
        File.AppendAllText(Path.Combine(Application.persistentDataPath, "cheddar-balance.jsonl"), line.ToString());
    }

    static string Number(float x)
    {
        return float.IsNaN(x) || float.IsInfinity(x) ? "0" : x.ToString("0.###", CultureInfo.InvariantCulture);
    }

    static string Quoted(string words)
    {
        var safe = new StringBuilder("\"");
        foreach (char c in words ?? "")
        {
            if (c == '"' || c == '\\') safe.Append('\\').Append(c);
            else if (c < ' ') safe.Append(' ');
            else safe.Append(c);
        }
        return safe.Append('"').ToString();
    }
}
