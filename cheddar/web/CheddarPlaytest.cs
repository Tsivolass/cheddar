// Tells Cheddar where a player is, so that a play test can say where they got stuck.
// Put this file anywhere in the Assets folder of your project. There is nothing to add to a scene.
// It only writes short lines into the log of the game (Player.log), and only on that computer.
//
// Better reports with one line of your own, wherever it fits:
//     CheddarPlaytest.Died();
//     CheddarPlaytest.Event("found the key");
//
// The player is the object with the tag Player, or else the main camera. Works in Unity 2021 and newer.

using System.Globalization;
using UnityEngine;
using UnityEngine.SceneManagement;

public sealed class CheddarPlaytest : MonoBehaviour
{
    const float Every = 1f;
    Transform player;
    float next;

    public static void Died() { Write("died"); }

    public static void Event(string name) { Write("event " + (name ?? "").Replace('\n', ' ').Replace('\r', ' ')); }

    static void Write(string words)
    {
        Debug.LogFormat(LogType.Log, LogOption.NoStacktrace, null, "{0}", "[cheddar] " + words);
    }

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Begin()
    {
        var holder = new GameObject("CheddarPlaytest");
        holder.hideFlags = HideFlags.HideInHierarchy;
        DontDestroyOnLoad(holder);
        holder.AddComponent<CheddarPlaytest>();
        Write("scene " + SceneManager.GetActiveScene().name);
        SceneManager.activeSceneChanged += Changed;
    }

    static void Changed(Scene before, Scene now) { Write("scene " + now.name); }

    void OnDestroy() { SceneManager.activeSceneChanged -= Changed; }

    void Update()
    {
        if (Time.unscaledTime < next) return;
        next = Time.unscaledTime + Every;
        if (player == null || !player.gameObject.activeInHierarchy) player = Find();
        if (player == null || Time.timeScale == 0f) return;
        Vector3 p = player.position;
        Write(string.Format(CultureInfo.InvariantCulture, "at {0:0.0} {1:0.0} {2:0.0}", p.x, p.y, p.z));
    }

    static Transform Find()
    {
        GameObject tagged = GameObject.FindWithTag("Player");
        if (tagged != null) return tagged.transform;
        return Camera.main != null ? Camera.main.transform : null;
    }
}
